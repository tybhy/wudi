"""无敌AI — 可复用聊天组件

封装了 chat.py 和 assistant.py 中重复的聊天逻辑（消息气泡、流式 AI、
搜索过滤、多选删除、右键菜单、节点面板等），通过参数化配置支持普通对话和助手两种场景。
"""

import flet as ft
import os
import json
import threading
import theme
import database
import logger
from ai_client import call_ai, call_ai_tool_loop, call_ai_tool_loop_stream, AIError, build_context, _truncate_to_budget
from skill_registry import get_registry
from components.avatar import build_avatar_grid, pick_and_upload_avatar
from components.modal import show_modal, show_snack
import resource_loader
from utils.tk_dialogs import tk_select_file as _tk_select_file
import utils.time as time
import shutil

# 多模型同屏对比：存储标记 + 单模型分隔标记（写入 messages 表，重载时解析成左右分屏）
COMPARE_MARKER = "<<COMPARE>>"
COMPARE_MODEL_SEP = "@@MODEL@@"


class ChatComponent:
    """可复用的聊天视图组件"""

    def __init__(
        self,
        page: ft.Page,
        conv_id: str,
        system_prompt: str,
        chat_name: str,
        agent_avatar: str = "default.png",
        *,
        show_node_panel: bool = True,
        enable_memory: bool = False,
    ):
        self.page = page
        self.conv_id = conv_id
        self.system_prompt = system_prompt
        self.chat_name = chat_name
        self.agent_avatar = agent_avatar
        self.show_node_panel = show_node_panel
        self.enable_memory = enable_memory

        # 运行时状态
        self.is_streaming = False
        self._stop_requested = False   # 用户点击「停止生成」时置 True，让流式循环提前结束
        self.is_selecting = False
        self.selected_msg_ids: set = set()
        self.is_re_editing = False
        self.re_edit_start_id: int | None = None
        self._search_keep_id: int | None = None   # 搜索后跳到的首条匹配，清空搜索框时保持滚动到此

        # 控件引用
        self.msg_list: ft.ListView | None = None
        self.input_field: ft.TextField | None = None
        self.search_field: ft.TextField | None = None
        self.status_text: ft.Text | None = None
        self.send_btn: ft.IconButton | None = None
        self.select_bar: ft.Container | None = None

        # 节点面板
        self.node_list: ft.Column | None = None
        self.node_panel_container: ft.Container | None = None
        self._panel_visible = True

        # 技能注册中心
        self.registry = get_registry()

        # 多模型同屏对比：开关状态 + 各模型流式运行时状态
        self.compare_mode = bool(database.get_conversation_field(self.conv_id, "compare_mode", 0))
        self._compare_state = {}      # model_id -> dict(cfg, live_text, col, name, full, error, done)
        self._compare_lock = threading.Lock()
        self._compare_remaining = 0
        self._compare_total = 0
        self._compare_session = 0   # 每次发起对比自增，隔离「流式进行中连发」导致的计数污染

        # 对话设置（可折叠面板用）
        self.agent_avatars = resource_loader.list_agents() or ["default.png"]
        self.selected_avatar = [self.agent_avatar]  # 用列表以便在闭包里修改
        self.settings_visible = False
        self._settings_arrow = None
        self._settings_content = None
        self._settings_prompt_field = None
        self.header = None  # 标题栏容器，改名/换头像时重建其内容

        # 线程锁：保护 msg_list.controls 的并发访问
        self._controls_lock = threading.Lock()

        # 分页加载状态（长对话只渲染最新一页，滚到顶/点按钮加载更早）
        self.PAGE_SIZE = 50
        self._bubble_checks = {}        # msg_id -> 勾选框控件（选择模式用，避免全量重建）
        self._total_count = 0           # 该对话消息总数
        self._first_loaded_id = None    # 当前已加载消息中最旧一条的 id
        self._loaded_count = 0          # 当前已加载到列表的消息数
        self._loading_older = False     # 防重入：正在加载更早消息
        self._just_loaded = False       # 抑制：加载后恢复滚动期间不触发再次加载
        self._has_more = False          # 是否还有更早消息未加载
        self._top_loader = None         # 顶部「加载更早消息」按钮（有更早消息时显示）

    # ================================================================
    # 公共入口
    # ================================================================

    def build(self):
        """构建并返回完整的聊天视图控件"""
        # 注册页面级键盘事件（flet 0.85 多行文本框的 Enter 被 Flutter 吃掉，
        # 文本框级 on_key_down 收不到，必须用页面级事件拦截）
        self.page.on_keyboard_event = self._on_page_key
        # 注册为「当前活跃聊天组件」，供 main 切页时调用 dispose() 取消后台流式线程
        self.page._active_chat_component = self
        return self._assemble_layout()

    def dispose(self):
        """切走页面时调用：取消后台流式、切断旧控件引用。

        Flet 0.85.3 跨线程改控件不刷新，旧的后台 AI 线程若继续跑，
        会反复 page.update() 已脱离页面的旧控件（既不刷新又浪费算力）。
        这里置停止标志 + 清空控件引用，让后台线程尽快退出且不再触碰 UI。
        """
        self._stop_requested = True
        # 若此对话一条消息都没发，删除空记录，避免「新建但没发」残留成历史
        try:
            with database.get_db_context() as conn:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
                    (self.conv_id,),
                ).fetchone()[0]
                if cnt == 0:
                    database.delete_conversation(self.conv_id)
        except Exception:
            pass
        # 切断旧控件引用（后台线程拿到 None 后相关刷新分支会直接 return）
        self.msg_list = None
        self.input_field = None
        self.search_field = None
        self.status_text = None
        self.send_btn = None
        self.stop_btn = None
        self.select_bar = None
        self.node_list = None
        self.node_panel_container = None
        self._live_text = None
        self._live_bubble = None
        self.scroll_down_btn = None
        self.header = None
        # 解除页面级键盘事件
        if self.page and self.page.on_keyboard_event is self._on_page_key:
            self.page.on_keyboard_event = None
        # 解除自己作为 active 的引用
        if getattr(self.page, "_active_chat_component", None) is self:
            self.page._active_chat_component = None

    # ================================================================
    # 布局组装
    # ================================================================

    def _assemble_layout(self):
        """组装聊天窗口布局"""
        self._init_controls()

        # 消息区：ListView 包进 Stack，右下角浮一个「回到底部」按钮
        msg_area = ft.Stack([
            self.msg_list,
            ft.Container(
                content=self.scroll_down_btn,
                right=16, bottom=16,
            ),
        ], expand=True)

        self.header = self._build_header()
        chat_column = ft.Column([
            self.header,
            ft.Container(height=1, bgcolor=theme.DIVIDER_COLOR),
            self._build_settings_panel(),
            self.select_bar,
            ft.Container(height=8),
            msg_area,
            self.status_text,
            ft.Row([self.sel_toolbar], alignment=ft.MainAxisAlignment.CENTER),
            ft.Row([self.input_field, self.send_btn, self.stop_btn], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.END),
        ], spacing=0, expand=True, tight=True)

        if self.show_node_panel:
            return ft.Row([
                ft.Container(content=chat_column, expand=True,
                             padding=ft.Padding(16, 16, 16, 16)),
                self.node_panel_container,
            ], expand=True, spacing=0)
        else:
            return ft.Container(content=chat_column, expand=True,
                                padding=ft.Padding(16, 16, 16, 16))

    # ================================================================
    # 控件初始化
    # ================================================================

    def _init_controls(self):
        """创建所有 Flet 控件"""

        self.msg_list = ft.ListView([], spacing=8, expand=True,
                                     padding=ft.Padding(16, 16, 16, 16),
                                     on_scroll=self._on_msg_scroll)

        # 「回到底部」浮动按钮（放在消息区右下角）
        self.scroll_down_btn = ft.IconButton(
            ft.Text("⬇", size=20),
            tooltip="回到底部",
            style=ft.ButtonStyle(bgcolor=theme.MAIN_COLOR, color=ft.Colors.WHITE,
                                 shape=ft.CircleBorder()),
            on_click=lambda e: self.page.run_task(self._scroll_to_end),
        )

        self.input_field = ft.TextField(
            hint_text="输入消息... 回车发送，Shift+回车换行",
            multiline=True, min_lines=1, max_lines=4, border_radius=12, expand=True,
        )

        self.send_btn = ft.IconButton(
            ft.Text("➤", size=20),
            style=ft.ButtonStyle(bgcolor=theme.MAIN_COLOR, color=ft.Colors.WHITE,
                                 shape=ft.CircleBorder()),
        )
        self.send_btn.on_click = lambda e: self.send_message()
        self.stop_btn = ft.IconButton(
            ft.Text("⏹", size=18),
            style=ft.ButtonStyle(bgcolor=ft.Colors.RED_400, color=ft.Colors.WHITE),
            on_click=lambda e: self.stop_streaming(),
            visible=False,
        )

        # 左键拖选 AI 回复文字后浮出的小工具条（GPT 范式：选区浮条，不依赖右键）
        self.sel_toolbar = ft.Container(
            visible=False,
            content=ft.Row([
                ft.TextButton("🌐 翻译此段",
                              on_click=lambda e: self.page.run_task(self._selection_action, "translate")),
                ft.TextButton("💡 解释此段",
                              on_click=lambda e: self.page.run_task(self._selection_action, "explain")),
                ft.TextButton("↩ 就此追问",
                              on_click=lambda e: self.page.run_task(self._selection_action, "ask")),
                ft.TextButton("📋 复制",
                              on_click=lambda e: self.page.run_task(self._selection_action, "copy")),
                ft.TextButton("✕", on_click=lambda e: self._hide_floating_toolbar()),
            ], spacing=2, tight=True),
            padding=ft.Padding(6, 4, 6, 4),
            bgcolor=theme.BG_WHITE,
            border_radius=10,
            shadow=ft.BoxShadow(blur_radius=10, color="#30000000"),
        )

        # 左键拖选时缓存选中文字（供选区浮条的「翻译此段/解释此段/就此追问」使用）
        self._sel_text = ""
        # 左键按下位置（用于浮条定位在鼠标附近）
        self._last_tap_x = 0
        self._last_tap_y = 0

        cancel_sel_btn = ft.TextButton("取消选择")
        cancel_sel_btn.on_click = lambda e: self.exit_select_mode()
        del_btn = ft.ElevatedButton(
            "🗑 删除(0)",
            style=ft.ButtonStyle(bgcolor=ft.Colors.RED_400, color=ft.Colors.WHITE),
        )
        del_btn.on_click = lambda e: self.batch_delete()

        self.select_bar = ft.Container(
            content=ft.Row([cancel_sel_btn, del_btn],
                           alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            padding=ft.Padding(left=12, right=12, top=6, bottom=6),
            bgcolor=ft.Colors.GREY_100, visible=False,
        )

        self.status_text = ft.Text("", size=12, color=theme.TEXT_SECONDARY)

        if self.show_node_panel:
            self._init_node_panel()

        self.load_messages()

    def _build_header(self):
        """构建标题栏（头像 + 聊天名称）"""
        avatar_path = os.path.join("resources", "agents", self.agent_avatar)
        has_avatar = os.path.exists(avatar_path)

        if has_avatar:
            avatar = ft.Image(
                src=avatar_path, width=32, height=32, fit=ft.BoxFit.COVER,
                border_radius=ft.BorderRadius(16, 16, 16, 16),
            )
        else:
            avatar = ft.Container(
                width=32, height=32, border_radius=ft.BorderRadius(16, 16, 16, 16),
                bgcolor=theme.MAIN_COLOR, alignment=ft.Alignment(0, 0),
                content=ft.Text(self.agent_avatar[:1].upper(), size=14,
                                color=ft.Colors.WHITE),
            )

        return ft.Container(content=ft.Row([
            avatar,
            ft.Text(self.chat_name, size=16, weight=ft.FontWeight.W_500),
        ], spacing=8))

    def _refresh_header(self):
        """改名 / 换头像后，重建标题栏内容（保留 self.header 容器引用）"""
        if self.header is None:
            return
        new_header = self._build_header()
        self.header.content = new_header.content
        try:
            self.page.update()
        except Exception:
            pass

    def _build_settings_panel(self):
        """可折叠的「对话设置」区：名称 / 头像 / 人设模板 / 系统提示词。

        默认折叠（只占一行标题）；点击标题展开后可修改，所有改动实时写入数据库。
        """
        # 对话名称
        name_field = ft.TextField(
            label="对话名称", value=self.chat_name, border_radius=8, width=300,
        )
        name_field.on_change = lambda e: self._save_setting("name", e.control.value.strip() or "新对话")

        # 头像选择
        avatar_row = ft.Row([], spacing=8)
        self._settings_avatar_row = avatar_row
        self._rebuild_avatars()
        upload_btn = ft.ElevatedButton("📤 上传头像")
        upload_btn.on_click = self._upload_avatar

        # 人设模板
        presets = resource_loader.list_presets()
        preset_options = [ft.dropdown.Option(key="", text="自定义（自己写）")]
        for p in presets:
            preset_options.append(ft.dropdown.Option(key=p["id"], text=f"{p['icon']} {p['name']}"))
        preset_dropdown = ft.Dropdown(
            value="", options=preset_options, border_radius=8, width=300, label="人设模板",
        )
        preset_dropdown.on_change = lambda e: self._on_preset_change(e.control.value)

        # 系统提示词
        prompt_field = ft.TextField(
            label="系统提示词（人设）", multiline=True, min_lines=2, max_lines=5,
            border_radius=8, width=420, value=self.system_prompt,
            hint_text="告诉 AI 它是谁、用什么风格说话...",
        )
        prompt_field.on_change = lambda e: self._save_setting("system_prompt", e.control.value or "")
        self._settings_prompt_field = prompt_field

        # 代码解释器开关（开启后 AI 可写 Python 代码在沙箱中运行）
        code_interp_value = self._is_code_interpreter_on()
        code_interp_switch = ft.Switch(
            label="🐍 代码解释器（让 AI 写代码并运行）",
            value=code_interp_value,
        )
        code_interp_switch.on_change = lambda e: self._save_setting(
            "code_interpreter", 1 if e.control.value else 0)
        self._settings_code_interp_switch = code_interp_switch

        # 知识库问答开关（开启后，本对话的 AI 会先检索本地知识库再回答）
        # 注意：一个对话可勾选【多个】知识库，存在 conversation_kbs 表；
        # 这里 _get_kb_settings 返回 (是否启用, [kb_id 列表])。
        kb_enabled_val, kb_ids = self._get_kb_settings()
        kb_ids = kb_ids or []
        has_kb = bool(database.list_knowledge_bases())
        kb_switch = ft.Switch(
            label="📚 知识库问答（AI 只基于你的资料回答）",
            value=kb_enabled_val,
            disabled=not has_kb,
        )
        # 已勾选知识库的名称（用于回显）
        all_kbs = {kid: kname for (kid, kname, _) in database.list_knowledge_bases()}
        sel_names = [all_kbs[k] for k in kb_ids if k in all_kbs]
        sel_text = "、".join(sel_names) if sel_names else "（未选择，点下方按钮）"
        kb_pick_btn = ft.Container(
            content=ft.Text("📂 选择文件夹", size=13,
                             color=ft.Colors.WHITE if (has_kb and kb_enabled_val) else ft.Colors.GREY_500),
            padding=ft.Padding(16, 8, 16, 8), border_radius=18,
            bgcolor=theme.MAIN_COLOR if (has_kb and kb_enabled_val) else ft.Colors.GREY_300,
            ink=True,
            disabled=not (has_kb and kb_enabled_val),
            on_click=lambda e: self._open_kb_picker(),
            tooltip="跳到知识库页勾选（可多选）",
        )
        kb_sel_disp = ft.Text(sel_text, size=12, color=theme.TEXT_SECONDARY)
        def _on_kb_switch(e):
            self._save_setting("kb_enabled", 1 if e.control.value else 0)
            on = bool(e.control.value)
            # 同步「选择知识库」按钮的可用态与配色
            kb_pick_btn.disabled = not (has_kb and on)
            kb_pick_btn.bgcolor = theme.MAIN_COLOR if (has_kb and on) else ft.Colors.GREY_300
            kb_pick_btn.content.color = ft.Colors.WHITE if (has_kb and on) else ft.Colors.GREY_500
            kb_pick_btn.update()
            if on and not kb_ids:
                show_snack(self.page, "点下方「选择文件夹」勾选要用的资料",
                            theme.MAIN_COLOR, duration=2500)
        kb_switch.on_change = _on_kb_switch
        self._settings_kb_switch = kb_switch
        self._settings_kb_pick_btn = kb_pick_btn

        # 多模型同屏对比开关（开启后一条消息并发发给多个模型，左右分屏看谁答得好）
        compare_switch = ft.Switch(
            label="🔀 多模型同屏对比（一条问题，多个模型一起答）",
            value=self.compare_mode,
        )
        def on_compare_change(e):
            # 切换即时生效：同时更新内存状态（send_message 用 self.compare_mode 判断）
            self.compare_mode = bool(e.control.value)
            self._save_setting("compare_mode", 1 if e.control.value else 0)
        compare_switch.on_change = on_compare_change
        self._settings_compare_switch = compare_switch

        # 展开 / 折叠标题行
        arrow = ft.Text("▸" if not self.settings_visible else "▾")
        title_row = ft.Row([
            ft.Text("⚙ 对话设置", size=13, weight=ft.FontWeight.W_500, color=theme.TEXT_SECONDARY),
            arrow,
        ], spacing=6)
        title_btn = ft.Container(
            content=title_row, padding=ft.Padding(4, 6, 4, 6),
            on_click=lambda e: self._toggle_settings(), ink=True,
        )

        content = ft.Container(
            content=ft.Column([
                ft.Row([name_field, upload_btn], spacing=8),
                avatar_row,
                preset_dropdown,
                prompt_field,
                code_interp_switch,
                kb_switch,
                kb_pick_btn,
                kb_sel_disp,
                compare_switch,
            ], spacing=8),
            visible=self.settings_visible,
            padding=ft.Padding(8, 8, 8, 8),
            bgcolor="#F0F4F8", border_radius=8,
        )
        self._settings_arrow = arrow
        self._settings_content = content
        return ft.Container(content=ft.Column([title_btn, content], spacing=2))

    def _rebuild_avatars(self):
        """依据当前 agent_avatars / selected_avatar 重建头像选择行"""
        build_avatar_grid(
            self._settings_avatar_row, self.agent_avatars, self.selected_avatar,
            self._select_avatar, size=36, show_name=False, border_radius=10,
        )

    def _select_avatar(self, afile):
        """选中某头像：更新选中态 + 存库 + 重建头像行 + 刷新标题栏"""
        self.selected_avatar[0] = afile
        self._save_setting("agent_avatar", afile)
        self._rebuild_avatars()
        self._refresh_header()
        self.page.update()

    def _toggle_settings(self):
        """切换「对话设置」展开 / 折叠"""
        self.settings_visible = not self.settings_visible
        if self._settings_content is not None:
            self._settings_content.visible = self.settings_visible
        if self._settings_arrow is not None:
            self._settings_arrow.value = "▾" if self.settings_visible else "▸"
        try:
            self.page.update()
        except Exception:
            pass

    def _save_setting(self, key, value):
        """把对话设置写入数据库，并同步到内存属性。"""
        if key == "name":
            self.chat_name = value
        elif key == "agent_avatar":
            self.agent_avatar = value
        elif key == "system_prompt":
            self.system_prompt = value
        with database.get_db_context() as conn:
            conn.execute(f"UPDATE conversations SET {key}=? WHERE id=?", (value, self.conv_id))
            conn.commit()
        if key in ("name", "agent_avatar"):
            self._refresh_header()

    def _on_preset_change(self, preset_id):
        """选人设模板时，自动填入系统提示词。"""
        if not preset_id:
            return
        preset = resource_loader.load_preset(preset_id)
        if preset:
            self._save_setting("system_prompt", preset.get("prompt", ""))
            if self._settings_prompt_field is not None:
                self._settings_prompt_field.value = preset.get("prompt", "")
                self.page.update()

    def _upload_avatar(self, e):
        """弹文件框选图片，复制到 resources/agents/ 并自动选中（复用公共头像上传）"""
        filename = pick_and_upload_avatar()
        if not filename:
            return
        self.agent_avatars = resource_loader.list_agents() or ["default.png"]
        self._select_avatar(filename)

    # ================================================================
    # 节点面板
    # ================================================================

    def _init_node_panel(self):
        """初始化节点面板控件"""
        self.node_list = ft.Column([], spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)
        self._panel_visible = True

        # 搜索框（从聊天顶部移入节点面板）
        self.search_field = ft.TextField(
            hint_text="搜索对话内容...", border_radius=16, height=36, width=180,
            content_padding=ft.Padding(left=12, right=12, top=None, bottom=None),
        )
        self.search_field.on_change = lambda e: self.filter_messages(e.control.value)

        toggle_btn = ft.IconButton(
            ft.Text("▶", size=18), tooltip="折叠/展开",
        )
        toggle_btn.on_click = lambda e: self._toggle_panel()

        self.node_panel_container = ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Text("对话节点", size=14, weight=ft.FontWeight.W_500),
                    toggle_btn,
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Container(height=1, bgcolor=theme.DIVIDER_COLOR),
                self.search_field,
                ft.Container(height=4),
                self.node_list,
            ], spacing=4),
            width=200, padding=10,
            border=ft.Border(left=ft.BorderSide(1, theme.DIVIDER_COLOR)),
            animate=ft.Animation(200, ft.AnimationCurve.EASE_IN_OUT),
        )

    def _toggle_panel(self):
        """切换节点面板展开/折叠"""
        self._panel_visible = not self._panel_visible
        self._rebuild_node_panel_container()

    def _rebuild_node_panel_container(self):
        """根据展开/折叠状态重建节点面板容器"""
        if self._panel_visible:
            toggle_btn = ft.IconButton(
                ft.Text("▶", size=18), tooltip="折叠/展开",
            )
            toggle_btn.on_click = lambda e: self._toggle_panel()
            self.node_panel_container.content = ft.Column([
                ft.Row([
                    ft.Text("对话节点", size=14, weight=ft.FontWeight.W_500),
                    toggle_btn,
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Container(height=1, bgcolor=theme.DIVIDER_COLOR),
                self.search_field,
                ft.Container(height=4),
                self.node_list,
            ], spacing=4)
            self.node_panel_container.width = 200
            self.node_panel_container.padding = 10
        else:
            expand_btn = ft.IconButton(
                ft.Text("☰", size=18), tooltip="展开节点面板",
            )
            expand_btn.on_click = lambda e: self._toggle_panel()
            self.node_panel_container.content = expand_btn
            self.node_panel_container.width = 40
            self.node_panel_container.padding = 5

    def build_node_panel(self):
        """刷新节点面板（显示用户消息缩略列表）"""
        if not self.show_node_panel or self.node_list is None:
            return
        self.node_list.controls.clear()

        # 分支树（若该对话属于某个分支家族，则在顶部渲染可导航的树）
        self._append_branch_tree()

        with database.get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, content, created_at FROM messages "
                "WHERE conversation_id=? AND role='user' ORDER BY id ASC",
                (self.conv_id,),
            )
            nodes = cursor.fetchall()

        search_keyword = self.search_field.value if self.search_field else ""

        for msg_id, content, created_at in nodes:
            title = content[:20].replace("\n", " ") + ("..." if len(content) > 20 else "")
            time_str = time.format_hm(created_at)

            if search_keyword and search_keyword not in content:
                continue

            is_greyed = (self.is_re_editing and self.re_edit_start_id is not None
                         and msg_id >= self.re_edit_start_id)

            c = ft.Container(
                content=ft.Row([
                    ft.Container(
                        width=6, height=6, border_radius=3,
                        bgcolor=theme.MAIN_COLOR if not is_greyed else theme.DIVIDER_COLOR,
                    ),
                    ft.Text(
                        title, size=12,
                        color=theme.TEXT_SECONDARY if not is_greyed else theme.DIVIDER_COLOR,
                        italic=is_greyed,
                    ),
                    ft.Text(
                        time_str, size=10,
                        color=theme.TEXT_SECONDARY if not is_greyed else theme.DIVIDER_COLOR,
                    ),
                ], spacing=4),
                padding=ft.Padding(left=8, right=8, top=4, bottom=4),
                border_radius=6,
            )
            if not is_greyed:
                c.on_click = lambda e, mid=msg_id: self._highlight_message(mid)
            self.node_list.controls.append(c)

    def _append_branch_tree(self):
        """在节点面板顶部渲染分支树（若该对话属于某个分支家族）。

        根对话在顶、子分支缩进嵌套；当前对话高亮，点击其它节点跳转过去。
        既不是某分支、也没有任何子分支时，不显示（避免单节点冗余）。
        """
        if not self.show_node_panel or self.node_list is None:
            return
        info = database.get_conversation_branch_info(self.conv_id)
        if info is None:
            return
        parent_id, branch_label, name = info
        children = database.get_branch_children(self.conv_id)
        if parent_id is None and not children:
            return

        # 构建整张家族树（id -> 节点，parent -> [子节点]）
        all_rows = database.get_all_conversations_tree()
        tree_map = {}
        children_map = {}
        for (cid, cname, cparent, clabel) in all_rows:
            tree_map[cid] = (cid, cname, cparent, clabel)
            children_map.setdefault(cparent, []).append(cid)

        root_id = database.get_branch_root(self.conv_id)

        self.node_list.controls.append(
            ft.Text("🌳 分支树", size=12, weight=ft.FontWeight.W_500,
                    color=theme.TEXT_SECONDARY)
        )

        def render(conv_id, depth, is_last=True):
            node = tree_map.get(conv_id)
            if node is None:
                return
            cid, cname, cparent, clabel = node
            is_current = (cid == self.conv_id)
            connector = "●" if depth == 0 else ("└" if is_last else "├")
            row = ft.Row([
                ft.Container(width=12 * depth),
                ft.Text(connector, size=11, color=theme.MAIN_COLOR),
                ft.Text(
                    cname, size=12,
                    color=theme.MAIN_COLOR if is_current else theme.TEXT_SECONDARY,
                    weight=ft.FontWeight.W_500 if is_current else ft.FontWeight.NORMAL,
                    italic=is_current,
                ),
            ], spacing=2)
            c = ft.Container(
                content=row,
                padding=ft.Padding(left=6, right=6, top=3, bottom=3),
                border_radius=6,
                bgcolor="#E8F5E9" if is_current else None,
            )
            if not is_current:
                c.on_click = lambda e, cid=cid: self._open_branch(cid)
            self.node_list.controls.append(c)
            kids = children_map.get(cid, [])
            for i, child in enumerate(kids):
                render(child, depth + 1, i == len(kids) - 1)

        render(root_id, 0)
        self.node_list.controls.append(
            ft.Container(height=1, bgcolor=theme.DIVIDER_COLOR,
                         margin=ft.Margin(top=4, bottom=4, left=0, right=0))
        )

    def _highlight_message(self, msg_id):
        """点击节点面板：滚动跳转到对应消息，并高亮闪烁目标气泡。

        scroll_to 在 0.85.3 是协程，须主线程 await（用 page.run_task 交事件循环）。
        """
        try:
            self._flash_message(msg_id)
            self.page.run_task(self._scroll_to_end, f"msg_{msg_id}", 400)
        except Exception:
            pass

    def _flash_message(self, msg_id):
        """给目标气泡加临时高亮边框（主线程直接改控件）；1.2 秒后清除。

        清除动作包在协程里由 page.run_task 交主线程执行（定时器线程不能直接改控件）。
        """
        if self.msg_list is None:
            return
        target_key = f"msg_{msg_id}"
        for c in self.msg_list.controls:
            if getattr(c, "key", None) == target_key:
                c.border = ft.Border.all(2, theme.MAIN_COLOR)
                break
        self.page.update()
        # 1.2 秒后清除高亮（仅调度，实际改动在协程里做）
        threading.Timer(
            1.2, lambda: self.page.run_task(self._clear_flash, msg_id)
        ).start()

    async def _clear_flash(self, msg_id):
        if self.msg_list is None:
            return
        target_key = f"msg_{msg_id}"
        for c in self.msg_list.controls:
            if getattr(c, "key", None) == target_key:
                c.border = None
                break
        self.page.update()

    async def _scroll_to_end(self, key=None, duration=120):
        """把消息列表滚动到底部（长回复时自动跟随最新内容）。

        重要：Flet 0.85.3 的 ListView.scroll_to 是【协程】，必须 await 才真正滚动；
        直接同步调用只会生成一个没被调度的协程 → 完全不滚动（之前长回复不跟随到底就是这个原因）。
        key 非空时跳转到对应消息（节点面板点击）。"""
        if self.msg_list is None:
            return
        try:
            if key:
                await self.msg_list.scroll_to(key=key, duration=duration)
            else:
                # offset 传极大值，由 ListView 自动 clamp 到最大滚动距离（即底部）
                await self.msg_list.scroll_to(offset=10**9, duration=duration)
        except Exception:
            pass

    # ================================================================
    # 消息气泡
    # ================================================================

    def _build_bubble(self, msg_id, role, content, created_at):
        """构建单条消息气泡"""
        # 多模型对比结果：左右分屏渲染（历史重载走这里，实时发送也走这里）
        if role == "assistant" and content.startswith(COMPARE_MARKER):
            return self._build_compare_bubble(msg_id, content, created_at)

        is_user = role == "user"
        is_selected = msg_id in self.selected_msg_ids
        time_str = created_at[-8:-3] if len(created_at) >= 8 else created_at

        if is_user:
            # 用户消息：不可选中（避免干扰），右键菜单由外层 GestureDetector 接管
            content_view = ft.Text(content, size=14, color=theme.TEXT_PRIMARY)
        else:
            # AI 回复：文字可选（左键拖选），选中后弹出浮条操作。
            # 注意：Flutter 桌面端可选文字上右键一定会弹系统『Select all』菜单，
            # 无法拦截。所以右键菜单通过气泡右上角的「···」按钮代替。
            content_view = ft.Markdown(
                content, selectable=True,
                extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                on_selection_change=self._on_text_selected,
            )

        checkbox = ft.Checkbox(
            value=is_selected, visible=self.is_selecting, fill_color=theme.MAIN_COLOR,
        )
        checkbox.on_change = lambda e, mid=msg_id: self.toggle_msg_selection(mid)
        self._bubble_checks[msg_id] = checkbox

        # 顶部信息行：角色标签 + 时间 + AI 消息右侧菜单按钮
        info_row = [
            ft.Text("你" if is_user else "AI", size=11,
                    color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_500),
            ft.Text(time_str, size=10, color=theme.TEXT_SECONDARY),
        ]
        if not is_user:
            info_row.append(ft.Container(expand=True))
            info_row.append(ft.IconButton(
                ft.icons.Icons.MORE_HORIZ, icon_size=16, opacity=0.5,
                tooltip="消息菜单",
                on_click=lambda e, mid=msg_id, r=role, c=content: (
                    self._on_right_click(e, mid, r, c)
                ),
            ))

        bubble = ft.Container(
            key=f"msg_{msg_id}",
            content=ft.Row([
                checkbox,
                ft.Column([
                    ft.Row(info_row, spacing=8),
                    content_view,
                ], spacing=2, expand=True),
            ], spacing=8),
            padding=ft.Padding(12, 12, 12, 12),
            border_radius=12,
            bgcolor="#E3F2FD" if is_user else "#F5F5F5",
            margin=ft.Margin(
                bottom=None, top=None,
                left=80 if is_user else 0,
                right=0 if is_user else 80,
            ),
        )

        # GestureDetector：左键按下→记位置（浮条定位用），左键点击→弹出浮条操作整段，
        # 右键→弹出自定义菜单（注意：Flutter 桌面端可选文字上右键只会弹出系统菜单，
        # 所以 AI 消息右键菜单通过右上角「···」按钮代替）
        return ft.GestureDetector(
            content=bubble,
            on_tap_down=lambda e: self._on_bubble_tap_down(e),
            on_tap=lambda e, mid=msg_id, r=role, c=content: self._on_bubble_tap(mid, r, c),
            on_secondary_tap_down=lambda e, mid=msg_id, r=role, c=content: self._on_right_click(e, mid, r, c),
        )

    # ================================================================
    # 消息加载 / 搜索
    # ================================================================

    def _count_messages(self):
        """返回该对话的消息总数"""
        try:
            with database.get_db_context() as conn:
                return conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
                    (self.conv_id,),
                ).fetchone()[0]
        except Exception:
            return 0

    def load_messages(self):
        """分页加载消息：默认只渲染最新的 PAGE_SIZE 条（避免长对话一次性重建所有气泡），
        加载完成后滚动到底部。还有更早消息时，在列表顶部放「加载更早消息」按钮，
        也可滚到顶部自动触发（见 _on_msg_scroll）。"""
        if self.msg_list is None:
            return
        # 切换/重载会话时清空选区缓存，避免跨消息残留
        self._sel_text = ""
        self._bubble_checks.clear()
        self.msg_list.controls.clear()

        total = self._count_messages()
        self._total_count = total
        page_size = self.PAGE_SIZE

        # 取最新的一页（ORDER BY id DESC LIMIT -> 反转为时间正序）
        with database.get_db_context() as conn:
            rows = conn.execute(
                "SELECT id, role, content, created_at FROM messages "
                "WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
                (self.conv_id, page_size),
            ).fetchall()
        rows.reverse()

        self._first_loaded_id = rows[0][0] if rows else None
        self._loaded_count = len(rows)
        self._has_more = total > len(rows)

        for row in rows:
            self.msg_list.controls.append(
                self._build_bubble(row[0], row[1], row[2], row[3])
            )
        # 还有更早消息：顶部放「加载更早」按钮
        if self._has_more:
            self._top_loader = self._make_top_loader()
            self.msg_list.controls.insert(0, self._top_loader)
        else:
            self._top_loader = None

        if self.show_node_panel:
            self.build_node_panel()

        # 初次加载期间抑制滚动事件，避免 on_scroll(pixels≈0) 误触发「加载更早」
        self._just_loaded = True
        self.page.update()
        try:
            self.page.run_task(self._scroll_to_end)
        except Exception:
            pass
        threading.Timer(0.6, self._clear_just_loaded).start()

    def _make_top_loader(self):
        """顶部「加载更早消息」按钮（点击加载上一页并插入到列表顶部）"""
        btn = ft.TextButton(
            "↑ 加载更早的消息",
            style=ft.ButtonStyle(color=theme.MAIN_COLOR),
            on_click=lambda e: self.load_older_messages(),
        )
        return ft.Container(
            content=btn, alignment=ft.Alignment(0, 0),
            padding=ft.Padding(0, 4, 0, 4),
        )

    def load_older_messages(self):
        """加载更早的一页（id < _first_loaded_id），插入到列表顶部，
        并滚动回原位置（scroll_to 原顶部消息的 key，避免画面跳动）。"""
        if self._loading_older or self._first_loaded_id is None:
            return
        if not self._has_more:
            return
        self._loading_older = True
        try:
            old_first_id = self._first_loaded_id
            restore_key = f"msg_{old_first_id}"
            page_size = self.PAGE_SIZE
            with database.get_db_context() as conn:
                rows = conn.execute(
                    "SELECT id, role, content, created_at FROM messages "
                    "WHERE conversation_id=? AND id < ? ORDER BY id DESC LIMIT ?",
                    (self.conv_id, old_first_id, page_size),
                ).fetchall()
            if not rows:
                # 没有更早消息了：收掉顶部按钮
                self._has_more = False
                if self._top_loader is not None and self._top_loader in self.msg_list.controls:
                    self.msg_list.controls.remove(self._top_loader)
                    self._top_loader = None
                    self.page.update()
                return
            rows.reverse()

            # 移除旧的顶部「加载更早」按钮（若存在），等会儿按需在最顶重新放
            if self._top_loader is not None and self._top_loader in self.msg_list.controls:
                self.msg_list.controls.remove(self._top_loader)

            for row in rows:
                self.msg_list.controls.insert(0, self._build_bubble(row[0], row[1], row[2], row[3]))

            self._first_loaded_id = rows[0][0]
            self._loaded_count += len(rows)
            self._has_more = (self._loaded_count < self._total_count)

            # 还有更早消息则重新放顶部按钮
            if self._has_more:
                self._top_loader = self._make_top_loader()
                self.msg_list.controls.insert(0, self._top_loader)
            else:
                self._top_loader = None

            self.page.update()
            # 恢复滚动位置：滚回原来的顶部消息（现在被推到下方），画面不跳
            self._just_loaded = True
            try:
                self.page.run_task(self._scroll_to_end, restore_key, 0)
            except Exception:
                pass
            threading.Timer(0.4, self._clear_just_loaded).start()
        finally:
            self._loading_older = False

    def _clear_just_loaded(self):
        self._just_loaded = False

    def _on_msg_scroll(self, e):
        """消息列表滚动事件：滚到顶部（pixels 接近 0）且还有更早消息时，自动加载上一页。"""
        if self._just_loaded or self._loading_older:
            return
        if not self._has_more:
            return
        try:
            if getattr(e, "pixels", 999) <= 8:
                self.load_older_messages()
        except Exception:
            pass

    def filter_messages(self, keyword):
        """按关键词搜索过滤消息。

        - 有内容：只显示匹配消息，并自动跳到【首条匹配】，把位置记到
          self._search_keep_id（供清空搜索框时保持滚动）。
        - 清空搜索框：恢复全部消息，但滚动保持在搜索结果处（不跳回顶部），
          让搜索完的画面就停在那里。
        """
        if self.msg_list is None:
            return
        if not keyword:
            self.load_messages()
            # 清空搜索：恢复全部消息，但滚动保持在搜索结果处
            if self._search_keep_id is not None:
                self.page.run_task(
                    self._scroll_to_end, f"msg_{self._search_keep_id}", 0
                )
            return
        # 搜索期间：清空分页状态（关闭「加载更早」），按匹配结果全量渲染
        self._bubble_checks.clear()
        self._first_loaded_id = None
        self._has_more = False
        self._top_loader = None
        self.msg_list.controls.clear()

        with database.get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, role, content, created_at FROM messages "
                "WHERE conversation_id=? AND content LIKE ? ORDER BY id ASC",
                (self.conv_id, f"%{keyword}%"),
            )
            rows = cursor.fetchall()

        for row in rows:
            self.msg_list.controls.append(
                self._build_bubble(row[0], row[1], row[2], row[3])
            )

        # 记下首条匹配，搜索完画面停在这里
        self._search_keep_id = rows[0][0] if rows else None
        self._loaded_count = len(rows)
        self._total_count = len(rows)

        if self.show_node_panel:
            self.build_node_panel()
        self.page.update()

        # 自动跳转到首条匹配消息
        if self._search_keep_id is not None:
            self.page.run_task(
                self._scroll_to_end, f"msg_{self._search_keep_id}", 400
            )

    # ================================================================
    # 选择模式（多选删除）
    # ================================================================

    def enter_select_mode(self, first_id=None):
        self.is_selecting = True
        self.selected_msg_ids.clear()
        if first_id:
            self.selected_msg_ids.add(first_id)
        if self.select_bar:
            self.select_bar.visible = True
        self._update_select_bar()
        # 重建一次（分页后只渲染最新 50 条，开销很小），让所有已加载消息
        # —— 含刚流式生成的最后一条 AI 回复 —— 都带上正确的勾选框。
        self.load_messages()

    def exit_select_mode(self):
        self.is_selecting = False
        self.selected_msg_ids.clear()
        if self.select_bar:
            self.select_bar.visible = False
        # 轻量：仅隐藏所有勾选框（不重建消息列表，保留当前阅读位置）
        for cb in self._bubble_checks.values():
            try:
                cb.visible = False
                cb.value = False
            except Exception:
                pass
        try:
            self.page.update()
        except Exception:
            pass

    def toggle_msg_selection(self, msg_id):
        if msg_id in self.selected_msg_ids:
            self.selected_msg_ids.discard(msg_id)
        else:
            self.selected_msg_ids.add(msg_id)
        self._update_select_bar()
        # 只更新当前这一条的勾选框，避免长对话每次勾选都全量重建（性能优化核心）
        cb = self._bubble_checks.get(msg_id)
        if cb is not None:
            try:
                cb.value = msg_id in self.selected_msg_ids
                cb.update()
            except Exception:
                pass

    def _update_select_bar(self):
        if self.select_bar is None:
            return
        count = len(self.selected_msg_ids)
        self.select_bar.content.controls[1].text = (
            f"删除({count})" if count > 0 else "删除(0)"
        )

    def batch_delete(self):
        if not self.selected_msg_ids:
            return
        ids = tuple(self.selected_msg_ids)
        database.delete_messages(ids)
        self.exit_select_mode()           # 先清选择态（轻量隐藏勾选框）
        self.load_messages()              # 删除是低频操作，重建一次以移除已删消息

    # ================================================================
    # 发送消息 + 流式 AI 回复
    # ================================================================

    def send_message(self):
        """发送用户消息并启动 AI 回复"""
        if self.is_streaming:
            return

        # 发送后清空选区缓存，避免「选中 A 后直接右击别的消息」的跨消息残留
        self._sel_text = ""

        text = self.input_field.value.strip()
        if not text:
            return

        # === 斜杠指令拦截 ===
        import slash_commands
        slash_result = slash_commands.parse_slash(text)
        if slash_result is not None:
            kind = slash_result[0]
            if kind == "wrap":
                # 提示词包装：改写 text，继续走原发送逻辑（下面的代码照常执行）
                text = slash_result[1]
            elif kind == "skill":
                # 技能触发：后台执行技能，结果作为 AI 消息回贴
                skill_name, kwargs = slash_result[1], slash_result[2]
                self._handle_skill_command(text, skill_name, kwargs)
                return
            elif kind == "action":
                # 特殊动作
                if slash_result[1] == "标题":
                    self._auto_title()
                return
            elif kind == "error":
                # 未知指令或参数错误，SnackBar 提示
                show_snack(self.page, slash_result[1], ft.Colors.ORANGE_600, duration=3000)
                return
        # === 斜杠指令拦截结束 ===

        # 重新编辑模式：删除当前消息及之后的所有消息
        if self.is_re_editing and self.re_edit_start_id is not None:
            database.delete_messages_from(self.conv_id, self.re_edit_start_id)
            self.is_re_editing = False
            self.re_edit_start_id = None
            self.status_text.value = ""
            self.status_text.color = theme.TEXT_SECONDARY

        # 无论是否重新编辑，都要把用户这条消息存库（助手内部顺带更新会话时间）
        database.append_message(self.conv_id, "user", text)

        self.input_field.value = ""
        # 发送后把焦点还给输入框，方便连续输入（focus 是异步方法，用 run_task 切主线程调度）
        try:
            self.page.run_task(self.input_field.focus)
        except Exception:
            pass
        self.is_streaming = True
        self._stop_requested = False
        self._live_text = None
        self._live_bubble = None
        self._final_text = ""
        self._set_streaming_ui(True)

        self.load_messages()
        try:
            self.page.run_task(self._scroll_to_end)   # 发送后自动滚到底，立刻看到自己刚发的消息
        except Exception:
            pass

        # 显示"思考中..."气泡
        thinking_bubble = ft.Container(
            content=ft.Row([
                ft.Text("● ● ●", size=14, color=theme.TEXT_SECONDARY),
                ft.Text("思考中...", size=13, color=theme.TEXT_SECONDARY),
            ], spacing=8),
            padding=ft.Padding(12, 12, 12, 12),
            bgcolor="#F5F5F5", border_radius=12,
            margin=ft.Margin(bottom=None, top=None, left=None, right=80),
        )
        self.msg_list.controls.append(thinking_bubble)
        thinking_index = len(self.msg_list.controls) - 1
        self.page.update()

        # 对比模式：并发发给多个已启用模型；否则普通单模型调用
        enabled = database.get_enabled_models()
        if self.compare_mode and len(enabled) >= 2:
            threading.Thread(target=self._do_compare_call, args=(thinking_index,), daemon=True).start()
        else:
            if self.compare_mode and len(enabled) < 2:
                show_snack(self.page,
                           "对比模式需要至少 2 个已启用的模型，已用单个模型回答。请到设置页『多模型同屏对比』里添加。",
                           ft.Colors.ORANGE_600, duration=3500)
            threading.Thread(target=self._do_ai_call, args=(thinking_index,), daemon=True).start()

    def _set_streaming_ui(self, streaming):
        """切换「发送 / 停止」按钮的可见与可用状态"""
        if self.send_btn is None or self.stop_btn is None:
            return
        if streaming:
            self.send_btn.visible = False
            self.send_btn.disabled = True
            self.stop_btn.visible = True
        else:
            self.send_btn.visible = True
            self.send_btn.disabled = False
            self.stop_btn.visible = False
        try:
            self.page.update()
        except Exception:
            pass

    def stop_streaming(self):
        """用户点击「停止生成」：请求流式循环提前结束（后台线程会在下一次分片检查到并 break）"""
        self._stop_requested = True

    def _handle_skill_command(self, original_text, skill_name, kwargs):
        """处理斜杠技能触发：把用户消息存库，后台执行技能，结果作为 AI 消息回贴。

        original_text: 用户输入的原始文本（如 /web_search Python教程）
        skill_name: 技能名（如 web_search）
        kwargs: 解析后的参数字典
        """
        # 先把用户输入的指令文本存为一条用户消息（让对话连贯）
        database.append_message(self.conv_id, "user", original_text)

        self.input_field.value = ""
        try:
            self.page.run_task(self.input_field.focus)
        except Exception:
            pass

        # 显示"执行中..."提示气泡
        running_bubble = ft.Container(
            content=ft.Row([
                ft.Text("⚡", size=14, color=theme.TEXT_SECONDARY),
                ft.Text(f"执行技能 [{skill_name}]...", size=13, color=theme.TEXT_SECONDARY),
            ], spacing=8),
            padding=ft.Padding(12, 12, 12, 12),
            bgcolor="#F5F5F5", border_radius=12,
            margin=ft.Margin(bottom=None, top=None, left=None, right=80),
        )
        self.msg_list.controls.append(running_bubble)
        running_index = len(self.msg_list.controls) - 1
        self.page.update()

        # 刷新消息列表（显示用户刚发的指令）
        self.load_messages()
        try:
            self.page.run_task(self._scroll_to_end)
        except Exception:
            pass

        # 后台线程执行技能
        def _run_skill():
            try:
                registry = get_registry()
                result = registry.execute(skill_name, timeout=60, **kwargs)
            except Exception as e:
                result = f"技能执行出错：{str(e)[:100]}"

            # 把结果作为 AI 消息存库 + 刷新 UI（必须用 run_task 回主线程）
            def _paste():
                try:
                    # 删掉"执行中..."气泡
                    if running_index < len(self.msg_list.controls):
                        self.msg_list.controls.pop(running_index)
                except Exception:
                    pass

                database.append_message(self.conv_id, "assistant", result)
                self.load_messages()
                try:
                    self.page.run_task(self._scroll_to_end)
                except Exception:
                    pass

            try:
                self.page.run_task(_paste)
            except Exception:
                pass

        threading.Thread(target=_run_skill, daemon=True).start()

    def _auto_title(self):
        """斜杠指令 /标题：让 AI 根据对话内容自动起一个短标题，存入 conversations.name"""
        # 取最近 10 条消息做摘要
        with database.get_db_context() as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE conversation_id=? "
                "ORDER BY id DESC LIMIT 10",
                (self.conv_id,),
            ).fetchall()
        if not rows:
            show_snack(self.page, "对话还没有内容，无法起标题", ft.Colors.ORANGE_600, duration=3000)
            return

        rows = list(reversed(rows))  # 恢复时间正序
        summary = "\n".join(
            f"{'用户' if r[0] == 'user' else 'AI'}：{(r[1] or '')[:80]}"
            for r in rows
        )

        show_snack(self.page, "正在生成标题...", duration=2000)

        def _do_title():
            try:
                from ai_client import call_ai
                prompt = (
                    "请根据以下对话内容，起一个简洁的标题（不超过10个字，不要书名号、不要引号）。"
                    "只输出标题文字本身，不要任何额外说明。\n\n"
                    f"{summary}"
                )
                title = call_ai(prompt)
                title = (title or "").strip().strip('"\'""''').strip()
                if not title:
                    title = "新对话"
                # 截断到 20 字以内
                title = title[:20]

                # 存库
                database.rename_conversation(self.conv_id, title)

                # 更新内存属性 + 刷新标题栏
                self.chat_name = title

                def _refresh():
                    self._refresh_header()
                    show_snack(self.page, f"标题已更新：{title}", ft.Colors.GREEN_400, duration=3000)

                self.page.run_task(_refresh)
            except Exception as e:
                lg = logger.get_logger()
                lg.error(f"自动标题出错: {e}")

                def _err():
                    show_snack(self.page, f"生成标题失败：{str(e)[:60]}", ft.Colors.RED_400, duration=3000)

                self.page.run_task(_err)

        threading.Thread(target=_do_title, daemon=True).start()

    def _do_ai_call(self, thinking_index):
        """在后台线程中执行 AI 调用 + 在主线程渲染回复

        重要：Flet 要求所有 UI 操作（改控件、刷新页面）都在主线程。
        所以后台线程只管调 API，拿到结果后把全部 UI 操作打包成
        一个 async 函数，用 page.run_task() 交给主线程执行。
        """
        try:
            # —— 以下全部在后台线程（不碰 UI）——
            # 拼接上下文：统一走 ai_client.build_context
            # （历史已在 send_message 时落库，含刚发的用户消息，故不重复传 user_message）
            mem_list = []
            if self.enable_memory:
                mem_list = self._get_memory_list()
            msgs = build_context(
                self.conv_id, self.system_prompt,
                assistant_memories=mem_list or None,
            )

            # 知识库 RAG：本对话启用了知识库时，先 BM25 跨库检索相关片段，
            # 拼进系统提示词，让 AI 只基于用户上传的资料回答（检索失败则跳过，不阻断对话）
            kb_enabled, kb_ids = self._get_kb_settings()
            if kb_enabled and kb_ids:
                try:
                    import rag
                    # 本次用户最新问题（build_context 已把刚发的用户消息放进 msgs 末尾）
                    user_query = ""
                    for m in reversed(msgs):
                        if m.get("role") == "user":
                            user_query = m.get("content", "")
                            break
                    retrieved = rag.retrieve_multi(kb_ids, user_query, top_k=4)
                    if retrieved:
                        msgs[0]["content"] += "\n\n" + rag.build_rag_context(retrieved)
                except Exception as e:
                    lg = logger.get_logger()
                    lg.warning(f"知识库检索失败（已跳过）: {e}")

            # 工具描述注入（追加到 system 末尾；超长则按预算丢弃最旧历史）
            # 代码解释器开关关闭时，把 run_python 技能从工具列表里隐藏
            disabled = database.get_disabled_skills()
            if not self._is_code_interpreter_on():
                disabled.add("run_python")
            tools = self.registry.get_tools(disabled=disabled)
            if tools:
                tool_desc = self.registry.get_tool_descriptions()
                msgs[0]["content"] += (
                    "\n\n你可以使用以下工具来帮助用户完成任务。"
                    "当需要时，直接调用对应函数即可。\n"
                    f"可用工具列表：\n{tool_desc}\n\n"
                    "重要：当你调用工具并获得返回结果后，必须直接基于工具返回的内容来回答用户，"
                    "绝不要说「看起来没有输出」「我再试一次」之类的话，也不要自己编造答案——"
                    "工具返回了什么就如实基于什么回答。"
                )
                _truncate_to_budget(msgs)

            # —— 统一流式输出：无论是否带工具都逐字显示，且支持中途停止 ——
            #    后台线程只负责收文本 + 查停止标志；所有控件改动都包进主线程
            #    run_task 协程执行（规避 Flet 0.85.3 跨线程改控件不刷新）。
            full_reply = ""
            self._live_text = None
            self._live_bubble = None
            self._final_text = ""

            async def _ensure_bubble():
                # 若在气泡建好前页面已被切走（dispose 把 msg_list 置 None），直接返回
                if self.msg_list is None:
                    return
                # 移除「思考中」气泡，原地放一个空的回复气泡（主线程）
                if len(self.msg_list.controls) > thinking_index:
                    self.msg_list.controls.pop(thinking_index)
                # 流式实时内容用 ft.Text（挂载后改 .value 可靠刷新；
                # 定型时再换回 ft.Markdown，见 _finalize）
                content_view = ft.Text(
                    "", selectable=False, size=14, color=theme.TEXT_PRIMARY,
                )
                time_str = time.format_hm(database.now_str())
                bubble = ft.Container(
                    content=ft.Column([
                        ft.Row([
                            ft.Text("AI", size=11, color=theme.TEXT_SECONDARY,
                                    weight=ft.FontWeight.W_500),
                            ft.Text(time_str, size=10, color=theme.TEXT_SECONDARY),
                        ], spacing=8),
                        content_view,
                    ], spacing=2, expand=True),
                    padding=ft.Padding(12, 12, 12, 12),
                    bgcolor="#F5F5F5", border_radius=12,
                    margin=ft.Margin(bottom=None, top=None, left=None, right=80),
                )
                gd = ft.GestureDetector(
                    content=bubble,
                    on_tap_down=lambda e: self._on_bubble_tap_down(e),
                    on_tap=lambda e: self._on_bubble_tap(None, "assistant",
                        getattr(self, "_final_text", "") or ""),
                    on_secondary_tap_down=lambda e: self._on_right_click(e, None, "assistant",
                        getattr(self, "_final_text", "") or ""),
                )
                self.msg_list.controls.append(gd)
                self._live_text = content_view
                self._live_bubble = bubble
                self.page.update()
                await self._scroll_to_end()   # 新气泡出现后滚到底，保证用户看到 AI 开头

            # 先在主线程建好空白气泡，并等待其完成（消除首屏竞态：
            # 避免流式已开、但气泡还没建好时开头分片被丢弃）
            fut = self.page.run_task(_ensure_bubble)
            if fut is not None:
                try:
                    fut.result()
                except Exception:
                    pass

            import time as _time
            last_update = [0.0]

            def _on_text(chunk):
                nonlocal full_reply
                full_reply += chunk
                now_t = _time.time()
                if now_t - last_update[0] >= 0.1:   # 节流刷新（约 10fps），避免每分片都更新
                    last_update[0] = now_t
                    captured = full_reply

                    async def _refresh(t):
                        # 工具调用完成后，下一轮文本开始输出时，把状态栏从
                        # 「正在调用工具：xxx…」恢复成「正在生成…」，否则会一直卡着
                        if (self.status_text is not None
                                and self.status_text.value
                                and self.status_text.value.startswith("正在调用工具")):
                            self.status_text.value = "正在生成…"
                            self.status_text.color = theme.TEXT_SECONDARY
                        if self._live_text is not None:
                            self._live_text.value = t
                            self.page.update()
                        await self._scroll_to_end()   # 长回复流式跟随：每次更新后滚到底
                    self.page.run_task(_refresh, captured)

            def _on_tool(name):
                async def _set():
                    if self.status_text is not None:
                        self.status_text.value = f"正在调用工具：{name}…"
                        self.status_text.color = theme.TEXT_SECONDARY
                        self.page.update()
                self.page.run_task(_set)

            def _stop_check():
                return self._stop_requested

            if tools:
                # 带工具的流式循环：文本逐字显示，工具调用时显示状态，可被停止
                final_reply = call_ai_tool_loop_stream(
                    msgs, tools, on_text=_on_text,
                    stop_check=_stop_check, on_tool_call=_on_tool)
            else:
                # 普通流式
                for chunk in call_ai(msgs, stream=True):
                    if self._stop_requested:
                        break
                    _on_text(chunk)
                final_reply = full_reply
            streamed = True

            # 保存 AI 回复到数据库（不碰 UI，后台线程可以操作 SQLite）
            database.append_message(self.conv_id, "assistant", final_reply)

            # 记忆自动提炼（仅启用记忆的对话，如「助手」）；先显示回复，记忆在后台慢慢生成
            if self.enable_memory:
                self._generate_memory()

            if streamed:
                # 流式分支已自行渲染气泡（实时内容用 ft.Text），这里定型：
                # 把 Text 换成 ft.Markdown（一次性创建可靠渲染），并恢复按钮状态
                self._final_text = final_reply

                async def _finalize():
                    self.is_streaming = False
                    self._set_streaming_ui(False)
                    if self.status_text is not None:
                        self.status_text.value = ""
                    if self._live_bubble is not None:
                        md_view = ft.Markdown(
                            final_reply, selectable=True,
                            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                            on_selection_change=self._on_text_selected,
                        )
                        # 气泡结构是 Column([Row[AI,time], content_view, Row[copy]])，
                        # content_view 在 index 1
                        col = self._live_bubble.content.controls
                        if len(col) > 1:
                            col[1] = md_view
                        if self._stop_requested and final_reply:
                            col.append(ft.Text("⏹ 已停止生成", size=11,
                                               color=theme.TEXT_SECONDARY, italic=True))
                    self.page.update()

                self.page.run_task(_finalize)
            else:
                # 工具分支：用原有 _render_reply 一次性渲染（含移除「思考中」气泡）
                async def _render_reply():
                    if self.msg_list is None:
                        return
                    # 1. 移除「思考中」气泡
                    if len(self.msg_list.controls) > thinking_index:
                        self.msg_list.controls.pop(thinking_index)
                    # 2. 构建 AI 回复气泡（文字可选，左键拖选弹出浮条）
                    content_view = ft.Markdown(
                        final_reply, selectable=True,
                        extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                        on_selection_change=self._on_text_selected,
                    )
                    time_str = time.format_hm(database.now_str())
                    bubble = ft.Container(
                        content=ft.Column([
                            ft.Row([
                                ft.Text("AI", size=11, color=theme.TEXT_SECONDARY,
                                        weight=ft.FontWeight.W_500),
                                ft.Text(time_str, size=10, color=theme.TEXT_SECONDARY),
                            ], spacing=8),
                            content_view,
                        ], spacing=2, expand=True),
                        padding=ft.Padding(12, 12, 12, 12),
                        bgcolor="#F5F5F5", border_radius=12,
                        margin=ft.Margin(bottom=None, top=None, left=None, right=80),
                    )
                    bubble = ft.GestureDetector(
                        content=bubble,
                        on_tap_down=lambda e: self._on_bubble_tap_down(e),
                        on_tap=lambda e, c=final_reply: self._on_bubble_tap(None, "assistant", c),
                        on_secondary_tap_down=lambda e, c=final_reply: self._on_right_click(e, None, "assistant", c),
                    )
                    self.msg_list.controls.append(bubble)
                    # 3. 恢复按钮状态
                    self.is_streaming = False
                    self._set_streaming_ui(False)
                    # 4. 刷新界面
                    self.page.update()

                self.page.run_task(_render_reply)

        except AIError as e:
            self.is_streaming = False
            self._set_streaming_ui(False)

            async def _show_err():
                if self.msg_list is not None and len(self.msg_list.controls) > thinking_index:
                    self.msg_list.controls.pop(thinking_index)
                show_snack(self.page, str(e), ft.Colors.RED_400, duration=4000)
            self.page.run_task(_show_err)
        except Exception as e:
            lg = logger.get_logger()
            lg.error(f"AI 调用异常: {type(e).__name__}: {e}")
            self.is_streaming = False
            self._set_streaming_ui(False)

            async def _show_err2():
                if self.msg_list is not None and len(self.msg_list.controls) > thinking_index:
                    self.msg_list.controls.pop(thinking_index)
                show_snack(self.page, f"发生错误：{str(e)[:80]}", ft.Colors.RED_400, duration=4000)

    # ================================================================
    # 右键菜单
    # ================================================================

    def _seg_for(self, content):
        """右键动作的作用对象：优先用左键选中的文字（self._sel_text 缓存），
        没有选中则退回整条消息内容兜底。在菜单项被点击时实时求值。"""
        seg = (getattr(self, "_sel_text", "") or "").strip()
        return seg or content

    def _do_re_edit(self, msg_id, content):
        """重新编辑：把该消息填回输入框，标记『从这条重新开始』（发送后清除其后对话）。"""
        if self.input_field:
            self.input_field.value = content
        self.re_edit_start_id = msg_id
        self.is_re_editing = True
        if self.status_text:
            self.status_text.value = "⚠ 发送后，此消息之后的所有对话将被清除"
            self.status_text.color = ft.Colors.ORANGE_600
        if self.show_node_panel:
            self.build_node_panel()

    def _ctx_menu_items(self, msg_id, role, content):
        """构建右键原生菜单项（ft.ContextMenu.secondary_items 用的 PopupMenuItem 列表）。

        - 操作整条消息：🌿 从此分叉 / ✏ 重新编辑 / 🗑 选择删除
        - 划词类：🌐 翻译 / 💡 解释（仅 AI 回复）/ ↩ 就此追问
          作用于『左键选中的文字』，没选中则整条兜底（见 _seg_for）。
        翻译/解释/追问用 page.run_task 交主线程执行（_selection_action 是协程）；
        _seg_for(content) 在点击那一刻求值，取到的是最后一次有效选区。
        """
        items = [
            ft.PopupMenuItem(content="🌿 从此分叉（保留原线，另开一条）",
                             on_click=lambda e, m=msg_id: self._do_branch(m)),
            ft.PopupMenuItem(content="✏ 重新编辑（从这条重新开始）",
                             on_click=lambda e, m=msg_id, c=content: self._do_re_edit(m, c)),
            ft.PopupMenuItem(content="🗑 选择删除（多选批量删）",
                             on_click=lambda e, m=msg_id: self.enter_select_mode(m)),
        ]
        if role == "assistant":
            items.append(ft.PopupMenuItem(
                content="🌐 翻译（选中/整段）",
                on_click=lambda e, c=content: self.page.run_task(
                    self._selection_action, "translate", self._seg_for(c))))
            items.append(ft.PopupMenuItem(
                content="💡 解释（选中/整段）",
                on_click=lambda e, c=content: self.page.run_task(
                    self._selection_action, "explain", self._seg_for(c))))
        items.append(ft.PopupMenuItem(
            content="↩ 就此追问（选中/整段）",
            on_click=lambda e, c=content: self.page.run_task(
                self._selection_action, "ask", self._seg_for(c))))
        items.append(ft.PopupMenuItem(
            content="📋 复制",
            on_click=lambda e, c=content: self.page.run_task(
                self._selection_action, "copy", c)))
        return items

    def _on_right_click(self, e, msg_id, role, content):
        """右键气泡 → 在点击位置弹出自定义菜单（避开系统『Select all』）"""
        self._close_ctx_menu()

        gpos = getattr(e, "global_position", None)
        gx = int(gpos.x) if gpos else 100
        gy = int(gpos.y) if gpos else 100

        btn_style = ft.ButtonStyle(padding=ft.Padding(14, 6, 14, 6))
        btns = []

        btns.append(ft.TextButton(
            "🌿 从此分叉（保留原线，另开一条）",
            on_click=lambda e, m=msg_id: (self._close_ctx_menu(), self._do_branch(m)),
            style=btn_style,
        ))
        btns.append(ft.TextButton(
            "✏ 重新编辑（从这条重新开始）",
            on_click=lambda e, m=msg_id, c=content: (self._close_ctx_menu(), self._do_re_edit(m, c)),
            style=btn_style,
        ))
        btns.append(ft.TextButton(
            "🗑 选择删除（多选批量删）",
            on_click=lambda e, m=msg_id: (self._close_ctx_menu(), self.enter_select_mode(m)),
            style=btn_style,
        ))

        if role == "assistant":
            btns.append(ft.Divider(height=1, color="#E0E0E0"))
            btns.append(ft.TextButton(
                "🌐 翻译（选中/整段）",
                on_click=lambda e, c=content: (self._close_ctx_menu(),
                    self.page.run_task(self._selection_action, "translate", self._seg_for(c))),
                style=btn_style,
            ))
            btns.append(ft.TextButton(
                "💡 解释（选中/整段）",
                on_click=lambda e, c=content: (self._close_ctx_menu(),
                    self.page.run_task(self._selection_action, "explain", self._seg_for(c))),
                style=btn_style,
            ))

        btns.append(ft.Divider(height=1, color="#E0E0E0"))
        btns.append(ft.TextButton(
            "↩ 就此追问（选中/整段）",
            on_click=lambda e, c=content: (self._close_ctx_menu(),
                self.page.run_task(self._selection_action, "ask", self._seg_for(c))),
            style=btn_style,
        ))
        btns.append(ft.TextButton(
            "📋 复制",
            on_click=lambda e, c=content: (self._close_ctx_menu(),
                self.page.run_task(self._selection_action, "copy", c)),
            style=btn_style,
        ))

        card = ft.Container(
            content=ft.Column(btns, spacing=0, tight=True),
            border_radius=10,
            bgcolor=theme.BG_WHITE,
            shadow=ft.BoxShadow(blur_radius=14, color="#40000000"),
            width=260,
        )

        overlay = ft.Container(
            expand=True,
            data="__ctx_menu__",
            on_click=lambda _: self._close_ctx_menu(),
            content=ft.Stack([
                ft.Container(content=card, left=gx, top=gy),
            ]),
        )
        self.page.overlay.append(overlay)
        self.page.update()

    def _on_bubble_tap_down(self, e):
        """左键按下→记住位置，供浮条定位在鼠标附近。"""
        gpos = getattr(e, "global_position", None)
        if gpos:
            self._last_tap_x = int(gpos.x)
            self._last_tap_y = int(gpos.y)

    def _show_floating_toolbar(self):
        """在鼠标点击位置附近弹浮窗（翻译/解释/追问/复制），模仿 GPT 风格。"""
        self._hide_floating_toolbar()
        # 如果 on_tap_down 没设过位置（比如选区事件从 Markdown 来），用 (100,100) 兜底
        x = self._last_tap_x if getattr(self, "_last_tap_x", None) else 100
        y = self._last_tap_y if getattr(self, "_last_tap_y", None) else 100
        # 在点击位置上方弹（如果太靠顶则改下方）
        fy = y - 46 if y > 80 else y + 20

        def _do(action):
            self._hide_floating_toolbar()
            self.page.run_task(self._selection_action, action)

        bar = ft.Container(
            content=ft.Row([
                ft.TextButton("🌐 翻译此段", on_click=lambda e: _do("translate")),
                ft.TextButton("💡 解释此段", on_click=lambda e: _do("explain")),
                ft.TextButton("↩ 就此追问", on_click=lambda e: _do("ask")),
                ft.TextButton("📋 复制",   on_click=lambda e: _do("copy")),
            ], spacing=2, tight=True),
            padding=ft.Padding(6, 4, 6, 4),
            bgcolor=theme.BG_WHITE,
            border_radius=10,
            shadow=ft.BoxShadow(blur_radius=12, color="#50000000"),
        )

        overlay = ft.Container(
            expand=True,
            data="__float_toolbar__",
            content=ft.Stack([
                ft.Container(content=bar, left=x, top=fy),
            ]),
        )
        self.page.overlay.append(overlay)
        self.page.update()

    def _hide_floating_toolbar(self):
        """移除鼠标附近浮窗。"""
        for m in list(self.page.overlay):
            if getattr(m, "data", None) == "__float_toolbar__":
                self.page.overlay.remove(m)
        try:
            self.page.update()
        except Exception:
            pass

    def _on_bubble_tap(self, msg_id, role, content):
        """左键点击气泡 → 缓存整段内容、在点击位置弹出浮窗（AI 消息）。"""
        self._sel_text = content or ""
        if role == "assistant":
            self._show_floating_toolbar()

    def show_context_menu(self, msg_id, role, content):
        """[已弃用] 旧的自定义 overlay 右键菜单，现改用 _on_right_click。
        保留仅为兼容潜在旧引用，正常路径不再调用。

        自定义 overlay 模态（不依赖 AlertDialog.open / page.dialog），
        规避 Flet 0.85.3 中弹窗关闭不可靠的问题。
        """

        def close_menu(e=None):
            self._close_ctx_menu()

        def do_re_edit():
            if self.input_field:
                self.input_field.value = content
            self.re_edit_start_id = msg_id
            self.is_re_editing = True
            if self.status_text:
                self.status_text.value = "⚠ 发送后，此消息之后的所有对话将被清除"
                self.status_text.color = ft.Colors.ORANGE_600
            if self.show_node_panel:
                self.build_node_panel()
            close_menu()

        def do_select():
            close_menu()
            self.enter_select_mode(msg_id)

        def do_branch():
            close_menu()
            self._do_branch(msg_id)

        def _sel_seg():
            """取『左键选中的文字』，没有选中则退回整条消息"""
            seg = (getattr(self, "_sel_text", "") or "").strip()
            return seg or content

        def do_translate(e):
            close_menu()
            self.page.run_task(self._selection_action, "translate", _sel_seg())

        def do_explain(e):
            close_menu()
            self.page.run_task(self._selection_action, "explain", _sel_seg())

        def do_ask(e):
            close_menu()
            self.page.run_task(self._selection_action, "ask", _sel_seg())

        reedit_mi = ft.TextButton("✏ 重新编辑（从这条重新开始）", on_click=lambda e: do_re_edit())
        del_mi = ft.TextButton("🗑 选择删除（多选批量删）", on_click=lambda e: do_select())
        branch_mi = ft.TextButton("🌿 从此分叉（保留原线，另开一条）", on_click=lambda e: do_branch())

        # 右键菜单：『操作整条消息』类 + 『划词』类（翻译/解释/追问作用于左键选中的字）
        menu_items = [branch_mi, reedit_mi, del_mi]
        if role == "assistant":
            menu_items.append(ft.TextButton("🌐 翻译此段", on_click=lambda e: do_translate(e)))
            menu_items.append(ft.TextButton("💡 解释此段", on_click=lambda e: do_explain(e)))
        menu_items.append(ft.TextButton("↩ 就此追问", on_click=lambda e: do_ask(e)))

        card = ft.Container(
            content=ft.Column(menu_items, spacing=0, tight=True),
            padding=8, border_radius=10, bgcolor=theme.BG_WHITE,
            shadow=ft.BoxShadow(blur_radius=12, color="#30000000"),
        )
        # 整屏半透明遮罩 + 居中卡片（用 Column 主轴竖直居中 + 内层 Row 主轴水平居中，避开 0.85.3 交叉轴对齐失效）
        menu = ft.Container(
            expand=True,
            bgcolor="rgba(0,0,0,0.45)",
            on_click=close_menu,
            data="__ctx_menu__",   # 用于按标识关闭（分叉后切换页面，避免旧菜单残留）
            content=ft.Column(
                [ft.Row([card], alignment=ft.MainAxisAlignment.CENTER)],
                expand=True,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
        )
        if menu not in self.page.overlay:
            self.page.overlay.append(menu)
        self.page.update()

    def _close_ctx_menu(self):
        """按标识移除右键菜单浮层（统一关闭入口，供分叉等场景复用）"""
        for m in list(self.page.overlay):
            if getattr(m, "data", None) == "__ctx_menu__":
                self.page.overlay.remove(m)
        try:
            self.page.update()
        except Exception:
            pass

    def _do_branch(self, msg_id):
        """从此分叉：复制当前消息及之前的历史到一条新分支对话，并打开它。

        分叉 = 保留原对话、另开一条线（与「重新编辑」原地覆盖不同）。
        """
        new_id = database.create_branch_conversation(self.conv_id, msg_id)
        if not new_id:
            show_snack(self.page, "分叉失败：源对话不存在", ft.Colors.RED_400, duration=3000)
            return
        # 先关掉旧菜单，再切换页面（否则菜单会残留在新页面上）
        self._close_ctx_menu()
        show_snack(self.page, "已分叉：原对话保留，已打开新分支", theme.MAIN_COLOR, duration=2500)
        cb = getattr(self.page, "open_chat", None)
        if cb:
            cb(new_id)

    def _open_branch(self, conv_id):
        """点击分支树节点：跳转到对应对话"""
        cb = getattr(self.page, "open_chat", None)
        if cb:
            cb(conv_id)

    # ================================================================
    # 选区捕获（左键拖选 → 缓存选中文字，供右键菜单翻译/解释/追问）
    # ================================================================

    def _on_text_selected(self, e):
        """选区变化回调（Markdown.on_selection_change / SelectionArea.on_change）。"""
        # Markdown.on_selection_change → TextSelectionChangeEvent(e.selected_text)
        # SelectionArea.on_change（旧）→ e.data 是选中文字字符串
        txt = ""
        s = getattr(e, "selected_text", None)
        if isinstance(s, str):
            txt = s.strip()
        if not txt:
            d = getattr(e, "data", None)
            if isinstance(d, str):
                txt = d.strip()
        if txt:
            self._sel_text = txt
            self._show_floating_toolbar()
        else:
            self._hide_floating_toolbar()

    async def _selection_action(self, action, seg=None):
        """划词动作：翻译此段 / 解释此段 / 就此追问。

        作用于「选中的文字」：菜单调用时显式传入 seg（左键选中的字或整条兜底）；
        省略 seg 时自动取 self._sel_text 缓存（左键选区事件写入）。
        """
        if seg is None:
            seg = getattr(self, "_sel_text", "") or ""
        seg = (seg or "").strip()
        if not seg:
            return

        if action == "ask":
            if self.input_field is not None:
                self.input_field.value = seg
                try:
                    self.input_field.focus()
                except Exception:
                    pass
                self.input_field.update()
            show_snack(self.page, "已把选中内容填入输入框，补充问题后发送",
                       ft.Colors.GREEN_400, duration=2500)
            self._hide_floating_toolbar()
            return

        if action == "copy":
            try:
                await self.page.clipboard.set(seg)
                show_snack(self.page, "已复制选中内容", ft.Colors.GREEN_400, duration=2000)
            except Exception:
                show_snack(self.page, "复制失败", ft.Colors.RED_400, duration=2000)
            self._hide_floating_toolbar()
            return

        # 翻译 / 解释：改用「独立小窗」单独调一次模型，不进正式对话、不存库、不进上下文
        self._show_explain_window(action, seg)
        self._hide_floating_toolbar()

    # ================================================================
    # 划词翻译 / 解释：独立小窗（不进正式对话、不存库、不进上下文）
    # ================================================================

    def _show_explain_window(self, action, seg):
        """划词翻译/解释：弹出独立小窗，单独调一次模型，不进正式对话、不存库。

        action: "translate" / "explain"
        seg:    左键选中的文字
        """
        is_translate = (action == "translate")
        title = "翻译" if is_translate else "解释"

        # 结果展示控件：用 ft.Text（挂载后改 .value 可靠刷新；不用 Markdown 避实时坑）
        result_text = ft.Text("生成中…", selectable=True, size=14,
                              color=theme.TEXT_PRIMARY)
        result_text.data = ""  # 存最终文本，供「复制 / 转入对话」读取

        # 选中内容预览（过长截断，避免小窗过高）
        preview = seg if len(seg) <= 200 else seg[:200] + "…"
        preview_ctrl = ft.Container(
            content=ft.Text(preview, size=12, italic=True,
                            color=theme.TEXT_SECONDARY, selectable=True),
            padding=8, bgcolor="#F5F5F5", border_radius=8,
            margin=ft.Margin(0, 4, 0, 8),
        )

        # 复制按钮：自定义控件，点击不关窗（show_modal 对 ft.Control 直接挂载）
        copy_btn = ft.TextButton(
            "📋 复制结果",
            on_click=lambda e: self.page.run_task(self._copy_explain_async, result_text),
        )

        # 转入对话回调：show_modal 三元组会在回调后自动关窗
        def _make_send():
            def _on_send(e):
                text = result_text.data or result_text.value
                combined = f"【{title}结果】\n{text}\n\n【原文】\n{seg}"
                if self.input_field is not None:
                    self.input_field.value = combined
                    self.send_message()
                return True  # 非 False → 自动关窗
            return _on_send

        show_modal(
            self.page,
            title=title,
            width=440,
            body=[
                ft.Text("选中内容：", size=12, color=theme.TEXT_SECONDARY),
                preview_ctrl,
                result_text,
            ],
            actions=[copy_btn, ("📤 转入对话", _make_send()), ("关闭", None)],
        )

        # 后台线程单独调一次模型（不阻塞 UI、不动控件；结果交主线程刷新）
        if is_translate:
            prompt = ("请把下面这段内容翻译成中文；若原文本身是中文则译为英文。"
                      "只做简要翻译，直接输出译文本身，不要加任何解释或前缀：\n\n" + seg)
        else:
            prompt = ("请用通俗易懂的中文简要解释下面这段内容的含义，必要时举例，"
                      "控制在几句话内：\n\n" + seg)
        messages = [
            {"role": "system",
             "content": "你是一个帮用户快速理解选中文字的助手，回答要简洁。"},
            {"role": "user", "content": prompt},
        ]
        threading.Thread(target=self._fetch_explain,
                         args=(messages, result_text), daemon=True).start()

    def _fetch_explain(self, messages, result_text):
        """后台线程：调一次模型拿完整文本，存进控件后交主线程刷新（线程安全）。"""
        try:
            text = call_ai(messages, stream=False)
        except AIError as e:
            text = f"出错了：{e}"
        except Exception as e:
            text = f"出错了：{str(e)[:120]}"
        result_text.data = text

        async def _set():
            result_text.value = text
            result_text.update()
        self.page.run_task(_set)

    async def _copy_explain_async(self, result_text):
        """复制小窗的解释结果（只读控件数据，不碰其他 UI）。"""
        text = result_text.data or result_text.value
        if not text or text == "生成中…":
            show_snack(self.page, "请等生成完成后再复制", ft.Colors.ORANGE_600, 2000)
            return
        try:
            await self.page.clipboard.set(text)
            show_snack(self.page, "已复制解释结果", ft.Colors.GREEN_400, 2000)
        except Exception:
            show_snack(self.page, "复制失败", ft.Colors.RED_400, 2000)

    # ================================================================
    # 工具方法
    # ================================================================

    def _on_page_key(self, e: ft.KeyboardEvent):
        """页面级键盘事件：Enter 发送，Shift+Enter 换行"""
        if self.input_field is None or not self.page:
            return
        # 按 Enter 且没按 Shift → 发送（只在聊天组件可见且输入框存在时生效）
        if e.key == "Enter" and not e.shift:
            # 粗略判断：当前页面显示的应该是聊天视图（由 main.py 在切页时清理事件）
            self.send_message()

    # ================================================================
    # 记忆摘要（仅 enable_memory=True 时使用）
    # ================================================================

    def _get_memory_list(self):
        """读取最近 N 条记忆摘要，返回字符串列表（供 build_context 注入 system 提示词）"""
        with database.get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT summary FROM assistant_memory ORDER BY id DESC LIMIT 10"
            )
            return [r[0] for r in cursor.fetchall()]

    def _generate_memory(self):
        """异步生成对话记忆摘要

        仅在对话较长（消息数 > 10 条）时生成，避免短对话也频繁消耗 API 调用。
        """
        MEMORY_THRESHOLD = 10  # 消息数超过该阈值才生成记忆摘要
        try:
            with database.get_db_context() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
                    (self.conv_id,),
                )
                msg_count = cursor.fetchone()[0]
                if msg_count <= MEMORY_THRESHOLD:
                    return  # 对话太短，暂不生成记忆

                cursor.execute(
                    "SELECT role, content FROM messages "
                    "WHERE conversation_id=? ORDER BY id DESC LIMIT 20",
                    (self.conv_id,),
                )
                recent = cursor.fetchall()

            if len(recent) < 4:
                return

            dialog = ""
            for role, content in reversed(recent):
                who = "用户" if role == "user" else "AI"
                dialog += f"{who}：{content[:200]}\n"

            summary_prompt = (
                "请用 100 字以内总结以下对话中关于用户的关键信息"
                "（偏好、正在做的事、个人信息等），只输出摘要文本，不要加前缀：\n\n"
                + dialog
            )

            result = call_ai(
                [{"role": "system", "content": "你是一个摘要助手，只输出简洁摘要。"},
                 {"role": "user", "content": summary_prompt}],
                stream=False,
            )
            if result:
                with database.get_db_context() as conn:
                    conn.execute(
                        "INSERT INTO assistant_memory (summary, created_at) VALUES (?, ?)",
                        (result.strip(), database.now_str()),
                    )
                    conn.commit()
                database.prune_memories()  # 记忆表封顶，避免无限增长
        except Exception as e:
            lg = logger.get_logger()
            lg.warning(f"生成记忆摘要失败: {e}")

    def _get_kb_settings(self):
        """读取当前对话的「知识库问答」设置，返回 (是否启用, [知识库id 列表])。

        一个对话可勾选多个知识库，存在 conversation_kbs 多对多表里。
        """
        try:
            enabled = False
            with database.get_db_context() as conn:
                row = conn.execute(
                    "SELECT kb_enabled FROM conversations WHERE id=?",
                    (self.conv_id,),
                ).fetchone()
            if row:
                enabled = bool(row[0])
            ids = database.get_conversation_kbs(self.conv_id)
            return enabled, ids
        except Exception:
            pass
        return False, []

    def _open_kb_picker(self):
        """从「对话设置 → 选择知识库」跳到知识库页选择模式，勾选完点确认自动跳回。"""
        try:
            # main.py 把 switch_page 挂到了 page 上（见 main.py）
            switch = getattr(self.page, "switch_page", None)
            if switch is not None:
                switch("knowledge", conv_id=self.conv_id)
                return
        except Exception:
            pass
        show_snack(self.page, "无法打开知识库选择", ft.Colors.RED_400)

    def _is_code_interpreter_on(self):
        """读取当前对话的「代码解释器」开关状态（conversations.code_interpreter 列）"""
        try:
            with database.get_db_context() as conn:
                row = conn.execute(
                    "SELECT code_interpreter FROM conversations WHERE id=?",
                    (self.conv_id,),
                ).fetchone()
            return bool(row and row[0])
        except Exception:
            return False

    # ================================================================
    # 多模型同屏对比
    # ================================================================

    def _build_compare_bubble(self, msg_id, content, created_at):
        """重载历史时，把 <<COMPARE>> 存储格式渲染成左右分屏的对比气泡。"""
        models = self._parse_compare_content(content)
        columns = []
        for (mid, name, text) in models:
            header = ft.Container(
                content=ft.Row([
                    ft.Container(width=8, height=8, border_radius=4, bgcolor=theme.MAIN_COLOR),
                    ft.Text(name, size=12, weight=ft.FontWeight.W_500, color=theme.TEXT_PRIMARY),
                ], spacing=6),
                padding=ft.Padding(8, 6, 8, 6), bgcolor="#ECEFF1", border_radius=6,
            )
            body = ft.Markdown(
                text or "（无内容）", selectable=False,
                extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
            )
            col = ft.Column([header, body], expand=1, spacing=4)
            columns.append(col)
        block = ft.Container(
            key=f"msg_{msg_id}",
            content=ft.Row(columns, spacing=8),
            padding=ft.Padding(0, 4, 0, 4),
            margin=ft.Margin(bottom=None, top=None, left=None, right=80),
            border=ft.Border(
                left=ft.BorderSide(1, theme.DIVIDER_COLOR),
                top=ft.BorderSide(1, theme.DIVIDER_COLOR),
                right=ft.BorderSide(1, theme.DIVIDER_COLOR),
                bottom=ft.BorderSide(1, theme.DIVIDER_COLOR),
            ),
            border_radius=12, bgcolor="#FAFAFA",
        )
        return block

    def _parse_compare_content(self, content):
        """解析 <<COMPARE>> 存储格式，返回 [(model_id, name, text), ...]"""
        lines = content.split("\n")
        models = []
        cur_id = None
        cur_name = None
        cur_body = []
        for line in lines[1:]:   # 跳过首行 marker
            if line.startswith(COMPARE_MODEL_SEP):
                if cur_id is not None:
                    models.append((cur_id, cur_name, "\n".join(cur_body)))
                rest = line[len(COMPARE_MODEL_SEP):]
                if "\t" in rest:
                    cur_id, cur_name = rest.split("\t", 1)
                else:
                    cur_id, cur_name = rest, rest
                cur_body = []
            else:
                cur_body.append(line)
        if cur_id is not None:
            models.append((cur_id, cur_name, "\n".join(cur_body)))
        return models

    def _do_compare_call(self, thinking_index):
        """对比模式：同一条 prompt 并发发给 N 个已启用模型，各自流式渲染到独立列。"""
        try:
            # 本次对比会话标识：自增，旧会话的后台线程完成时会因标识不符而放弃计数，
            # 避免「流式进行中又发一条对比消息」导致 _compare_remaining 被旧线程污染、提前定稿。
            self._compare_session += 1
            my_session = self._compare_session

            models = database.get_enabled_models()
            if len(models) < 2:
                # 兜底：模型不足时退回普通单模型调用
                self._do_ai_call(thinking_index)
                return

            # 构造共享上下文（历史 + 系统提示词，不带工具，保证各模型可比）
            mem_list = []
            if self.enable_memory:
                mem_list = self._get_memory_list()
            msgs = build_context(
                self.conv_id, self.system_prompt,
                assistant_memories=mem_list or None,
            )

            # 准备每个模型的对比状态 + UI 列
            self._compare_state = {}
            columns = []
            for m in models:
                # 字段留空（空串 / None）→ 置为 None，让 ai_client._resolve_config 回退全局配置
                def _norm(v):
                    return None if (v is None or (isinstance(v, str) and v.strip() == "")) else v
                model_cfg = {
                    "api_url": _norm(m["api_url"]),
                    "api_key": _norm(m["api_key"]),
                    "model": _norm(m["model_name"]),
                    "temperature": m["temperature"],
                }
                live_text = ft.Text("", selectable=False, size=14, color=theme.TEXT_PRIMARY)
                header = ft.Container(
                    content=ft.Row([
                        ft.Container(width=8, height=8, border_radius=4, bgcolor=theme.MAIN_COLOR),
                        ft.Text(m["name"], size=12, weight=ft.FontWeight.W_500, color=theme.TEXT_PRIMARY),
                    ], spacing=6),
                    padding=ft.Padding(8, 6, 8, 6), bgcolor="#ECEFF1", border_radius=6,
                )
                col = ft.Column([header, live_text], expand=1, spacing=4)
                self._compare_state[m["id"]] = {
                    "cfg": model_cfg, "live_text": live_text, "col": col,
                    "name": m["name"], "full": "", "error": None, "done": False,
                }
                columns.append(col)

            compare_block = ft.Container(
                key=f"cmp_{self.conv_id}_{thinking_index}",
                content=ft.Row(columns, spacing=8),
                padding=ft.Padding(0, 4, 0, 4),
                margin=ft.Margin(bottom=None, top=None, left=None, right=80),
                border=ft.Border(
                    left=ft.BorderSide(1, theme.DIVIDER_COLOR),
                    top=ft.BorderSide(1, theme.DIVIDER_COLOR),
                    right=ft.BorderSide(1, theme.DIVIDER_COLOR),
                    bottom=ft.BorderSide(1, theme.DIVIDER_COLOR),
                ),
                border_radius=12, bgcolor="#FAFAFA",
            )

            # 在主线程把"思考中"气泡替换成对比块
            async def _mount():
                if self.msg_list is None:
                    return
                if len(self.msg_list.controls) > thinking_index:
                    self.msg_list.controls.pop(thinking_index)
                self.msg_list.controls.insert(thinking_index, compare_block)
                self.page.update()
                await self._scroll_to_end()
            fut = self.page.run_task(_mount)
            if fut is not None:
                try:
                    fut.result()
                except Exception:
                    pass

            # 并发启动每个模型的流式线程（携带本次会话标识，用于隔离连发污染）
            self._compare_total = len(models)
            self._compare_remaining = len(models)
            for m in models:
                threading.Thread(
                    target=self._run_compare_model, args=(m["id"], list(msgs), my_session),
                    daemon=True,
                ).start()

        except AIError as e:
            self._compare_fallback_error(thinking_index, e)
        except Exception as e:
            lg = logger.get_logger()
            lg.error(f"对比调用异常: {e}")
            self._compare_fallback_error(thinking_index, e)

    def _run_compare_model(self, model_id, msgs, session):
        """单模型流式线程：把上下文发给该模型，逐字刷新对应列。

        session: 本次对比会话标识。若与当前 ChatComponent 的 _compare_session 不符，
        说明已经发起了新的对比（用户连发），本线程属于旧会话，应直接丢弃、不污染计数。
        """
        if session != self._compare_session:
            return
        state = self._compare_state.get(model_id)
        if state is None:
            return
        cfg = state["cfg"]
        full = [""]
        last_update = [0.0]
        import time as _time

        def _on_text(chunk):
            full[0] += chunk
            now_t = _time.time()
            if now_t - last_update[0] >= 0.1:   # 节流刷新（约 10fps）
                last_update[0] = now_t
                captured = full[0]
                lt = state["live_text"]

                async def _refresh(t):
                    if self.msg_list is None or lt.page is None:
                        return
                    lt.value = t
                    self.page.update()
                    await self._scroll_to_end()
                self.page.run_task(_refresh, captured)

        def _stop_check():
            return self._stop_requested

        try:
            call_ai_tool_loop_stream(
                msgs, tools=None, on_text=_on_text,
                stop_check=_stop_check, model_config=cfg,
            )
            state["full"] = full[0]
        except AIError as e:
            state["error"] = str(e)
            state["full"] = f"⚠ {e}"
        except Exception as e:
            state["error"] = str(e)
            state["full"] = f"⚠ 出错：{str(e)[:120]}"
        finally:
            if session != self._compare_session:
                # 旧会话线程：直接放弃，不污染新会话的计数
                return
            state["done"] = True
            with self._compare_lock:
                self._compare_remaining -= 1
                if self._compare_remaining <= 0:
                    self.page.run_task(self._finalize_compare)

    async def _finalize_compare(self):
        """所有模型都结束后：把各列 Text 换成 Markdown 定型，存库，恢复按钮。"""
        # 把每列 Text 换成 Markdown（定型渲染，可靠）
        for st in self._compare_state.values():
            try:
                md = ft.Markdown(
                    st["full"] or "（无内容）", selectable=False,
                    extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                )
                col = st["col"]
                if len(col.controls) > 1:
                    col.controls[1] = md
            except Exception:
                pass

        # 组装存储内容
        parts = [COMPARE_MARKER]
        for mid in self._compare_state:
            st = self._compare_state[mid]
            parts.append(f"{COMPARE_MODEL_SEP}{mid}\t{st['name']}")
            parts.append(st["full"])
        content = "\n".join(parts)

        # 存库（主线程协程，直接写 SQLite 安全）
        try:
            database.append_message(self.conv_id, "assistant", content)
        except Exception as e:
            lg = logger.get_logger()
            lg.error(f"对比结果存库失败: {e}")

        # 恢复 UI / 流式状态
        self.is_streaming = False
        self._set_streaming_ui(False)
        if self.status_text is not None:
            self.status_text.value = ""
        if self.msg_list is not None:
            self.page.update()

    def _compare_fallback_error(self, thinking_index, e):
        """对比前置步骤出错（如上下文构建失败）：移除思考气泡并提示。"""
        self.is_streaming = False
        self._set_streaming_ui(False)

        async def _show_err():
            if self.msg_list is not None and len(self.msg_list.controls) > thinking_index:
                self.msg_list.controls.pop(thinking_index)
            msg = str(e) if isinstance(e, AIError) else f"发生错误：{str(e)[:80]}"
            show_snack(self.page, msg, ft.Colors.RED_400, duration=4000)
        self.page.run_task(_show_err)

