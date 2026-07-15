"""无敌 AI — 节点式工作流画布

ComfyUI 风格的拖拽画布：把「对话节点」升级成可视化工作流。
输入节点 → 模型节点 → 翻译节点 → 输出节点，一条贝塞尔曲线串起来自动跑。

Flet 0.85.3 关键约束（已逐一规避）：
- 节点拖拽：用 ft.GestureDetector 的 on_pan_update（官方推荐的「Stack 内可拖拽卡片」方案，
  实时跟手；GestureDetector 本身是 LayoutControl，自带 left/top，节点自己移动、连线在同回调里
  实时重绘，从构造上消除「隐藏残影 / 松手闪现 / 卡片消失」的问题）。增量位移用 e.local_delta。
- 画布滚动：Stack 没有 scroll 参数，用「外层 Column(scroll) + 内层 Row(scroll) 包 Stack」的经典组合。
- 连线：用 ft.Canvas + cv.Path/cv.CubicTo 画贝塞尔曲线（最底层，节点在其上）。
- 弹窗：统一用 components.modal.show_modal（规避 AlertDialog 关不掉 / 交叉轴对齐失效）。
- 提示条：components.modal.show_snack（两步 update 才会立即弹出）。
- 后台线程改 UI：引擎在后台线程回调，必须包进 page.run_task 交主线程刷新。

连线数据模型（connections）是唯一真相：每张卡片的 sources 在保存时由 connections 反推，
与 workflow_engine 的读取逻辑保持一致。
"""

import json

import flet as ft
import flet.canvas as cv
import theme
import database
import workflow_engine
from components.modal import show_modal, show_snack as _modal_show_snack


# === 画布 / 节点尺寸常量（像素）===
CANVAS_W = 2000          # 画布逻辑宽（可滚动）
CANVAS_H = 1400          # 画布逻辑高
NODE_W = 220             # 节点卡片宽
NODE_H = 96              # 节点卡片高（固定，端口据此定位）

# 节点状态 → 颜色
STATUS_COLOR = {
    "waiting": "#BDBDBD",
    "running": theme.MAIN_COLOR,
    "done": "#43A047",
    "failed": "#E53935",
}


class WorkflowCanvas:
    """节点式工作流画布的主控制器（一个实例对应一个页面）。"""

    def __init__(self, page: ft.Page):
        self.page = page
        self.wf_id = None
        self.wf_name = ""
        self.cards = []            # 节点 dict 列表
        self.connections = []      # 连线 dict 列表 {from, to, condition}
        self.card_index = {}       # id -> 节点 dict
        self.node_views = {}       # id -> 节点可视控件引用
        self.result_views = {}     # id -> 运行结果文本控件
        self.link_from = None      # 连线模式下：起点节点 id
        self.selected_id = None    # 当前选中的节点 id
        self.run_status = {}       # id -> 运行状态（与选中态解耦，避免选中别节点时清掉运行灯）
        self._single_cid = None    # 流式单节点运行锁定的目标 id
        self.link_text_control = None  # 连线横幅里的动态文本控件
        self._attached = False     # root 是否已挂到页面（挂上前勿 page.update）
        # 右侧节点设置面板的显隐由 self.inspector_panel.visible 控制，并与工具栏按钮高亮态同步

        # ===== 顶部工具栏 =====
        self.wf_dropdown = ft.Dropdown(
            width=200, height=40, label="工作流",
            on_select=self._on_wf_change, border_color=theme.MAIN_COLOR,
        )
        new_btn = ft.Container(
            content=ft.Text("➕ 新建", size=13, color=ft.Colors.WHITE),
            padding=ft.Padding(14, 8, 14, 8), border_radius=8,
            bgcolor=theme.MAIN_COLOR, ink=True, on_click=self._on_new_wf,
        )
        rename_btn = ft.Container(
            content=ft.Text("✏️ 重命名", size=13, color=theme.TEXT_PRIMARY),
            padding=ft.Padding(12, 8, 12, 8), border_radius=8,
            bgcolor=theme.BG_SIDEBAR, border=ft.Border.all(1, theme.DIVIDER_COLOR),
            ink=True, on_click=self._on_rename_wf,
        )
        del_btn = ft.Container(
            content=ft.Text("🗑️ 删除", size=13, color=ft.Colors.RED_400),
            padding=ft.Padding(12, 8, 12, 8), border_radius=8,
            bgcolor=theme.BG_SIDEBAR, border=ft.Border.all(1, theme.DIVIDER_COLOR),
            ink=True, on_click=self._on_delete_wf,
        )
        add_node_btn = ft.Container(
            content=ft.Text("🧩 添加节点", size=13, color=ft.Colors.WHITE),
            padding=ft.Padding(14, 8, 14, 8), border_radius=8,
            bgcolor=theme.MAIN_COLOR_DARK, ink=True, on_click=self._on_add_card,
        )
        run_btn = ft.Container(
            content=ft.Text("▶ 运行", size=13, color=ft.Colors.WHITE),
            padding=ft.Padding(16, 8, 16, 8), border_radius=8,
            bgcolor="#2E7D32", ink=True, on_click=self._on_run,
        )
        self.run_sel_btn = ft.Container(
            content=ft.Text("▶ 运行选中", size=13, color=ft.Colors.WHITE),
            padding=ft.Padding(14, 8, 14, 8), border_radius=8,
            bgcolor="#1976D2", ink=True, on_click=self._on_run_selected,
            disabled=True, opacity=0.5,
        )
        save_btn = ft.Container(
            content=ft.Text("💾 保存", size=13, color=theme.TEXT_PRIMARY),
            padding=ft.Padding(14, 8, 14, 8), border_radius=8,
            bgcolor=theme.BG_SIDEBAR, border=ft.Border.all(1, theme.DIVIDER_COLOR),
            ink=True, on_click=lambda e: self._save_and_toast(),
        )
        # 节点设置：点此按钮切换右侧浮动检视面板的显隐（与「添加/运行/保存」同处一行）
        self.inspector_btn = ft.Container(
            content=ft.Text("⚙ 节点设置", size=13, color=theme.TEXT_PRIMARY),
            padding=ft.Padding(14, 8, 14, 8), border_radius=8,
            bgcolor=theme.BG_SIDEBAR, border=ft.Border.all(1, theme.DIVIDER_COLOR),
            ink=True, on_click=self._toggle_inspector_panel,
        )

        # 顶部工具栏：wrap=True 自适应换行——窗口变窄时按钮自动折行，不会被挤出/截断。
        # 两组之间用一个固定宽度的间隔容器做视觉分组；窄屏换行后它会自然落在中间。
        toolbar = ft.Row(
            [self.wf_dropdown, new_btn, rename_btn, del_btn,
             ft.Container(width=14),   # 两组之间的视觉间隔；窄屏换行后自然落下
             add_node_btn, run_btn, self.run_sel_btn, save_btn, self.inspector_btn],
            alignment=ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=8, run_spacing=8, wrap=True,
        )

        # ===== 连线提示横幅（默认隐藏）=====
        self.link_text_control = ft.Text(self._link_text(), size=13, color=ft.Colors.WHITE)
        self.link_banner = ft.Container(
            content=ft.Row([
                ft.Text("🔗 正在连线：", size=13, color=ft.Colors.WHITE, weight=ft.FontWeight.W_500),
                self.link_text_control,
                ft.Container(expand=True),
                ft.Container(
                    content=ft.Text("取消", size=12, color=ft.Colors.WHITE),
                    padding=ft.Padding(10, 4, 10, 4), border_radius=6,
                    bgcolor=ft.Colors.RED_400, ink=True,
                    on_click=lambda e: self._cancel_link(),
                ),
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor="#FB8C00", padding=ft.Padding(12, 8, 12, 8), border_radius=8,
            visible=False, margin=ft.Margin(0, 0, 0, 8),
        )

        # ===== 画布区（双滚动包 Stack）=====
        self.canvas_bg = ft.Container(
            width=CANVAS_W, height=CANVAS_H,
            bgcolor="#FCFCFC", border=ft.Border.all(1, theme.DIVIDER_COLOR),
        )
        self.canvas_paint = cv.Canvas(width=CANVAS_W, height=CANVAS_H, shapes=[])
        self.canvas_stack = ft.Stack(
            width=CANVAS_W, height=CANVAS_H,
            controls=[self.canvas_bg, self.canvas_paint],
        )
        self.canvas_hscroll = ft.Row(
            scroll=ft.ScrollMode.AUTO, controls=[self.canvas_stack], expand=True,
        )
        self.canvas_scroll = ft.Column(
            scroll=ft.ScrollMode.AUTO, controls=[self.canvas_hscroll], expand=True,
        )
        # 画布区直接作为页面布局的一部分（外层用 Row 横排「画布 + 右侧节点设置面板」），
        # 不再用 Stack 定位垫底，避免浮动遮挡。
        self.canvas_area = self.canvas_scroll

        # ===== 右侧检视面板 =====
        # 节点编辑器
        self.editor_placeholder = ft.Container(
            content=ft.Column([
                ft.Text("🧩", size=36, color=theme.DIVIDER_COLOR, text_align=ft.TextAlign.CENTER),
                ft.Container(height=8),
                ft.Text("未选中节点", size=13, color=theme.TEXT_SECONDARY,
                        text_align=ft.TextAlign.CENTER),
                ft.Text("点画布上的节点，或点「🧩 添加节点」", size=11,
                        color=theme.TEXT_SECONDARY, text_align=ft.TextAlign.CENTER),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            alignment=ft.Alignment(0, 0), padding=ft.Padding(top=30, left=0, right=0, bottom=0),
        )
        self.editor_name = ft.TextField(label="节点名称", height=44,
                                        border_color=theme.MAIN_COLOR,
                                        on_change=self._on_name_change)
        self.editor_prompt = ft.TextField(label="系统提示词（该节点扮演的角色）",
                                          multiline=True, min_lines=3, max_lines=8,
                                          border_color=theme.MAIN_COLOR,
                                          on_change=self._on_prompt_change)
        self.editor_sources_col = ft.Column([], spacing=4, scroll=ft.ScrollMode.AUTO)
        del_node_btn = ft.Container(
            content=ft.Text("🗑️ 删除此节点", size=13, color=ft.Colors.RED_400),
            padding=ft.Padding(12, 8, 12, 8), border_radius=8,
            bgcolor=theme.BG_SIDEBAR, border=ft.Border.all(1, theme.DIVIDER_COLOR),
            ink=True, on_click=self._on_delete_card,
        )
        self.editor_card = ft.Container(
            content=ft.Column([
                ft.Text("节点设置", size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                ft.Container(height=8),
                self.editor_name,
                ft.Container(height=6),
                self.editor_prompt,
                ft.Container(height=10),
                ft.Text("来源节点（勾选后，其输出会传入本节点）", size=12,
                        color=theme.TEXT_SECONDARY),
                ft.Container(height=4),
                self.editor_sources_col,
                ft.Container(height=12),
                del_node_btn,
            ], spacing=0),
            visible=False,
        )
        node_editor_box = ft.Container(
            content=ft.Stack(controls=[self.editor_placeholder, self.editor_card]),
            padding=ft.Padding(14, 14, 14, 14), border_radius=10,
            border=ft.Border.all(1, theme.DIVIDER_COLOR), bgcolor=theme.BG_CARD,
        )

        # 连线列表
        self.conn_list = ft.Column([], spacing=4, scroll=ft.ScrollMode.AUTO)
        conn_box = ft.Container(
            content=ft.Column([
                ft.Text("连线列表", size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                ft.Container(height=6),
                self.conn_list,
            ], spacing=0),
            padding=ft.Padding(14, 14, 14, 14), border_radius=10,
            border=ft.Border.all(1, theme.DIVIDER_COLOR), bgcolor=theme.BG_CARD,
        )

        # 运行结果
        self.result_col = ft.Column([], spacing=8, scroll=ft.ScrollMode.AUTO)
        result_box = ft.Container(
            content=ft.Column([
                ft.Text("运行结果", size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                ft.Container(height=6),
                self.result_col,
            ], spacing=0),
            padding=ft.Padding(14, 14, 14, 14), border_radius=10,
            border=ft.Border.all(1, theme.DIVIDER_COLOR), bgcolor=theme.BG_CARD,
        )

        # ===== 节点设置面板（停靠在画布右侧，是页面布局的一部分，不是浮在画布上的卡片）=====
        # 这样它永远不会被画布盖住，也不会被窗口尺寸裁切；内容超高时在面板内独立滚动。
        self.inspector_close = ft.Container(
            content=ft.Text("✕", size=14, color=theme.TEXT_SECONDARY),
            width=28, height=28, alignment=ft.Alignment(0, 0), border_radius=6,
            ink=True, on_click=self._toggle_inspector_panel, tooltip="收起节点设置",
        )
        self.inspector_body = ft.Column(
            [node_editor_box, conn_box, result_box],
            spacing=10, scroll=ft.ScrollMode.AUTO, expand=True,
        )
        self.inspector_panel = ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Text("节点设置", size=14, weight=ft.FontWeight.W_600,
                            color=theme.TEXT_PRIMARY),
                    ft.Container(expand=True),
                    self.inspector_close,
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Divider(height=1, color=theme.DIVIDER_COLOR),
                self.inspector_body,
            ], spacing=10, expand=True),
            width=320,
            padding=ft.Padding(14, 14, 14, 14), border_radius=12,
            border=ft.Border.all(1, theme.DIVIDER_COLOR),
            bgcolor=theme.BG_CARD,
            visible=False,   # 默认收起，由工具栏「⚙ 节点设置」按钮或选中节点时展开
        )

        # ===== 整体布局：上方工具栏 + 画布（自适应展开）+ 右侧停靠的节点设置面板 =====
        # body 用 Row 横排：画布 expand 占满剩余宽度，节点设置面板固定 320 宽（可收起）。
        # cross_axis_alignment=STRETCH 让两者都撑满高度，面板绝不会被裁切。
        self.body = ft.Row(
            controls=[self.canvas_area, self.inspector_panel],
            expand=True, spacing=0,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.root = ft.Container(
            content=ft.Column([
                toolbar,
                self.link_banner,
                ft.Container(height=8),
                self.body,
            ], spacing=0, expand=True),
            expand=True, bgcolor=theme.BG_WHITE,
            padding=ft.Padding(24, 24, 24, 24),
        )

        # 初始化：若无工作流则种一个示例，再加载第一个
        self._ensure_seed()
        self._refresh_wf_list()
        self._load_first()

    # ============================================================
    # 工作流列表 / 切换
    # ============================================================
    def _ensure_seed(self):
        """若没有任何工作流，种一个示例工作流，方便直接看到效果。"""
        rows = database.list_workflows()
        if rows:
            return
        wf_id = database.create_workflow("示例工作流")
        cards = [
            {"id": "in", "name": "输入", "prompt": "你负责接收用户原始问题并原样输出。",
             "left": 120.0, "top": 120.0},
            {"id": "m1", "name": "模型A", "prompt": "你是一个严谨的助手，用中文回答用户问题。",
             "left": 480.0, "top": 120.0},
            {"id": "m2", "name": "翻译", "prompt": "把输入内容翻译成英文，只输出译文。",
             "left": 840.0, "top": 120.0},
        ]
        conns = [
            {"from": "in", "to": "m1", "condition": ""},
            {"from": "m1", "to": "m2", "condition": ""},
        ]
        database.save_workflow(wf_id, "示例工作流", cards, conns)

    def _refresh_wf_list(self):
        rows = database.list_workflows()
        self.wf_dropdown.options = [
            ft.dropdown.Option(key=r[0], text=r[1]) for r in rows
        ]
        if rows and self.wf_id not in [r[0] for r in rows]:
            self.wf_dropdown.value = rows[0][0]
        elif self.wf_id:
            self.wf_dropdown.value = self.wf_id

    def _load_first(self):
        rows = database.list_workflows()
        if not rows:
            return
        self._load(rows[0][0])

    def _on_wf_change(self, e):
        if self.wf_dropdown.value:
            self._load(self.wf_dropdown.value)

    def _on_new_wf(self, e):
        def do_create(ev):
            wf_id = database.create_workflow("新工作流")
            self.wf_id = wf_id
            self._refresh_wf_list()
            self.wf_dropdown.value = wf_id
            self._load(wf_id)
            self._show_snack("已新建工作流", ft.Colors.GREEN_400)
        show_modal(page=self.page, title="新建工作流",
                   body=ft.Text("将创建一个空工作流，可在画布上添加节点。",
                                size=13, color=theme.TEXT_SECONDARY),
                   actions=[("取消", None),
                            ("新建", do_create, ft.ButtonStyle(color=ft.Colors.GREEN_400))])
        self.page.update()

    def _on_rename_wf(self, e):
        if not self.wf_id:
            self._show_snack("请先选择工作流", ft.Colors.ORANGE_600)
            return
        field = ft.TextField(label="工作流名称", value=self.wf_name,
                             border_color=theme.MAIN_COLOR)

        def do_rename(ev):
            if not field.value or not field.value.strip():
                self._show_snack("名称不能为空", ft.Colors.ORANGE_600)
                return False
            database.rename_workflow(self.wf_id, field.value.strip())
            self.wf_name = field.value.strip()
            self._refresh_wf_list()
            self.page.update()
            self._show_snack("已重命名", ft.Colors.GREEN_400)
        show_modal(page=self.page, title="重命名工作流", body=[field],
                   actions=[("取消", None),
                            ("保存", do_rename, ft.ButtonStyle(color=ft.Colors.GREEN_400))])
        self.page.update()

    def _on_delete_wf(self, e):
        if not self.wf_id:
            return

        def do_delete(ev):
            database.delete_workflow(self.wf_id)
            self.wf_id = None
            self._refresh_wf_list()
            rows = database.list_workflows()
            if rows:
                self._load(rows[0][0])
            else:
                self._clear_canvas()
                self.wf_name = ""
                self.wf_dropdown.value = None
                self._show_snack("已删除", ft.Colors.GREEN_400)
        show_modal(page=self.page, title="删除工作流？",
                   body=ft.Text(f"确定删除「{self.wf_name}」？此操作不可恢复。",
                                size=13, color=theme.TEXT_SECONDARY),
                   actions=[("取消", None),
                            ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400))])
        self.page.update()

    # ============================================================
    # 加载 / 清空画布
    # ============================================================
    def _load(self, wf_id):
        row = database.get_workflow(wf_id)
        if not row:
            return
        self.wf_id = row[0]
        self.wf_name = row[1]
        try:
            self.cards = json.loads(row[2] or "[]")
        except Exception:
            self.cards = []
        try:
            self.connections = json.loads(row[3] or "[]")
        except Exception:
            self.connections = []
        self.card_index = {c["id"]: c for c in self.cards}
        self.selected_id = None
        self.run_status = {}
        self.link_from = None
        self._cancel_link()
        # 清掉旧节点可视
        self.canvas_stack.controls = [self.canvas_bg, self.canvas_paint]
        self.node_views = {}
        self.result_views = {}
        self.result_col.controls.clear()
        # 建节点
        for c in self.cards:
            self._add_node_view(c)
        self._rebuild_conn_list()
        self._show_editor_placeholder()
        self._redraw_connections()
        self._update()

    def _clear_canvas(self):
        self.cards = []
        self.connections = []
        self.card_index = {}
        self.selected_id = None
        self.run_status = {}
        self.link_from = None
        self.canvas_stack.controls = [self.canvas_bg, self.canvas_paint]
        self.node_views = {}
        self.result_views = {}
        self.result_col.controls.clear()
        self._show_editor_placeholder()
        self._rebuild_conn_list()
        self._redraw_connections()
        self._update()

    # ============================================================
    # 节点可视构建
    # ============================================================
    def _add_node_view(self, card):
        cid = card["id"]
        left = float(card.get("left", 80))
        top = float(card.get("top", 80))

        status_dot = ft.Container(width=10, height=10, border_radius=5,
                                  bgcolor=STATUS_COLOR["waiting"])
        name_text = ft.Text(card.get("name", "节点"), size=13,
                             weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY,
                             expand=True, overflow=ft.TextOverflow.ELLIPSIS)
        preview = ft.Text(
            (card.get("prompt") or "")[:42] or "（未设置提示词）",
            size=11, color=theme.TEXT_SECONDARY, max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        sources_label = ft.Text("", size=10, color=theme.TEXT_SECONDARY)

        header = ft.Row(
            [ft.Text("🧩", size=14), name_text, status_dot],
            alignment=ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.CENTER, spacing=6,
        )
        card_visual = ft.Container(
            content=ft.Column([header, preview, sources_label], spacing=4),
            width=NODE_W, height=NODE_H, padding=10,
            bgcolor=theme.BG_CARD,
            border=ft.Border.all(1, theme.DIVIDER_COLOR),
            border_radius=10,
            shadow=ft.BoxShadow(blur_radius=6, color="#15000000"),
            on_click=lambda e, c=cid: self._on_card_tap(c),
            ink=True,
        )
        # 输入端口（左侧）
        in_port = ft.Container(
            width=16, height=16, border_radius=8,
            bgcolor="#ECEFF1", border=ft.Border.all(2, theme.MAIN_COLOR),
            left=0, top=NODE_H / 2 - 8,
            on_click=lambda e, c=cid: self._on_port_click(c, "in"),
            tooltip="输入端口：点它完成连线", ink=True,
        )
        # 输出端口（右侧）
        out_port = ft.Container(
            width=16, height=16, border_radius=8,
            bgcolor=theme.MAIN_COLOR,
            left=NODE_W - 16, top=NODE_H / 2 - 8,
            on_click=lambda e, c=cid: self._on_port_click(c, "out"),
            tooltip="输出端口：点它开始连线", ink=True,
        )
        node_root = ft.Stack(
            width=NODE_W, height=NODE_H,
            controls=[card_visual, in_port, out_port],
        )
        # GestureDetector 本身是 LayoutControl，自带 left/top（定位生效），
        # 用 on_pan_update 实时跟手拖拽：节点自己移动，连线也在同一回调里实时重绘。
        # 不需要隐藏残影、不会有松手闪现、更不会卡片消失——这是官方推荐的拖拽方案。
        gesture = ft.GestureDetector(
            content=node_root, left=left, top=top,
            width=NODE_W, height=NODE_H,
            mouse_cursor=ft.MouseCursor.MOVE,
            drag_interval=10,
        )
        # 注意：必须在 gesture 赋值完成后再挂回调，否则 lambda 默认参数里引用
        # gesture 会触发 UnboundLocalError（构造时尚未绑定）。
        gesture.on_pan_update = lambda e, g=gesture, c=cid: self._on_pan_update(e, g, c)
        gesture.on_pan_end = lambda e, c=cid: self._on_pan_end(c)

        self.node_views[cid] = {
            "gesture": gesture,
            "card": card_visual,
            "dot": status_dot,
            "name_text": name_text,
            "preview": preview,
            "sources_label": sources_label,
            "out_port": out_port,
            "in_port": in_port,
        }
        self._update_sources_label(cid)
        self.canvas_stack.controls.append(gesture)

    def _update_sources_label(self, cid):
        v = self.node_views.get(cid)
        if not v:
            return
        srcs = [c["from"] for c in self.connections if c["to"] == cid]
        if not srcs:
            v["sources_label"].value = "来源：无（起始节点）"
        else:
            names = [self.card_index.get(s, {}).get("name", s) for s in srcs]
            v["sources_label"].value = "来源：" + "、".join(names)

    def _refresh_node_appearance(self, cid):
        """按「运行状态 + 是否选中」刷新节点外观：圆点=运行状态，边框=选中优先于状态色。"""
        v = self.node_views.get(cid)
        if not v:
            return
        status = self.run_status.get(cid, "waiting")
        color = STATUS_COLOR.get(status, STATUS_COLOR["waiting"])
        v["dot"].bgcolor = color
        if self.selected_id == cid:
            v["card"].border = ft.Border.all(2, theme.MAIN_COLOR)
        else:
            w = 2 if status in ("running", "done", "failed") else 1
            v["card"].border = ft.Border.all(w, color)

    def _update_node_status(self, cid, status):
        # 记录运行状态，与选中态解耦——避免选中别的节点时把上节点的运行结果灯清掉
        self.run_status[cid] = status
        self._refresh_node_appearance(cid)

    # ============================================================
    # 连线绘制（贝塞尔曲线）
    # ============================================================
    def _redraw_connections(self):
        shapes = []
        for conn in self.connections:
            a = self.card_index.get(conn["from"])
            b = self.card_index.get(conn["to"])
            if not a or not b:
                continue
            x1 = float(a.get("left", 0)) + NODE_W
            y1 = float(a.get("top", 0)) + NODE_H / 2
            x2 = float(b.get("left", 0))
            y2 = float(b.get("top", 0)) + NODE_H / 2
            dx = max(50, abs(x2 - x1) * 0.5)
            line_color = theme.MAIN_COLOR
            if self.link_from and conn["from"] == self.link_from:
                line_color = "#FB8C00"
            shapes.append(cv.Path(
                elements=[
                    cv.Path.MoveTo(x1, y1),
                    cv.Path.CubicTo(x1 + dx, y1, x2 - dx, y2, x2, y2),
                ],
                paint=ft.Paint(color=line_color, stroke_width=2,
                               style=ft.PaintingStyle.STROKE),
            ))
        self.canvas_paint.shapes = shapes

    # ============================================================
    # 端口点击 / 连线逻辑
    # ============================================================
    def _on_port_click(self, cid, kind):
        if kind == "out":
            if self.link_from == cid:
                self._cancel_link()
                return
            self.link_from = cid
            v = self.node_views.get(cid)
            if v:
                v["out_port"].bgcolor = "#FB8C00"
            self.link_banner.visible = True
            self._update_banner_text()
            self._redraw_connections()
            self.page.update()
        elif kind == "in":
            if self.link_from and self.link_from != cid:
                self._complete_link(self.link_from, cid)
            else:
                self._show_snack("请先点某个节点的「输出端口」开始连线",
                                 ft.Colors.ORANGE_600)

    def _on_card_tap(self, cid):
        """点节点卡片本体：连线模式下完成连线，否则选中编辑。"""
        if self.link_from and self.link_from != cid:
            self._complete_link(self.link_from, cid)
            return
        self._select_card(cid)

    def _complete_link(self, from_id, to_id):
        if from_id == to_id:
            self._show_snack("不能连到自己", ft.Colors.ORANGE_600)
            return
        # 去重
        for c in self.connections:
            if c["from"] == from_id and c["to"] == to_id:
                self._show_snack("这两条节点已连线", ft.Colors.ORANGE_600)
                self._cancel_link()
                return
        # 自环保护
        self.connections.append({"from": from_id, "to": to_id, "condition": ""})
        self._cancel_link()
        self._update_sources_label(to_id)
        self._rebuild_conn_list()
        self._redraw_connections()
        self._save()
        # 若正在编辑目标节点，刷新来源勾选
        if self.selected_id == to_id:
            self._rebuild_sources_editor()
        self.page.update()

    def _cancel_link(self):
        if self.link_from:
            v = self.node_views.get(self.link_from)
            if v:
                v["out_port"].bgcolor = theme.MAIN_COLOR
        self.link_from = None
        self.link_banner.visible = False
        self._redraw_connections()

    def _update_banner_text(self):
        if self.link_text_control is None:
            return
        name = self.card_index.get(self.link_from, {}).get("name", "?")
        self.link_text_control.value = f"从「{name}」出发——点击目标节点的输入端口完成连线"

    def _link_text(self):
        return "点击目标节点的输入端口完成连线"

    def _rebuild_conn_list(self):
        self.conn_list.controls.clear()
        if not self.connections:
            self.conn_list.controls.append(ft.Text(
                "还没有连线。点节点的输出端口(右)→输入端口(左)即可连接。",
                size=11, color=theme.TEXT_SECONDARY))
            return
        for i, conn in enumerate(self.connections):
            a = self.card_index.get(conn["from"], {})
            b = self.card_index.get(conn["to"], {})
            label = f"{a.get('name', conn['from'])} → {b.get('name', conn['to'])}"
            if conn.get("condition"):
                label += f"  〔条件:{conn['condition']}〕"
            row = ft.Container(
                content=ft.Row([
                    ft.Text(label, size=12, color=theme.TEXT_PRIMARY,
                            expand=True, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Container(
                        content=ft.Text("✕", size=12, color=ft.Colors.RED_400),
                        width=24, height=24, alignment=ft.Alignment(0, 0),
                        border_radius=6, ink=True,
                        on_click=lambda e, idx=i: self._on_remove_conn(idx),
                    ),
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding(8, 6, 8, 6),
                border_radius=6, bgcolor=theme.BG_SIDEBAR,
            )
            self.conn_list.controls.append(row)

    def _on_remove_conn(self, idx):
        if 0 <= idx < len(self.connections):
            conn = self.connections[idx]
            self.connections.pop(idx)
            self._update_sources_label(conn["to"])
            self._rebuild_conn_list()
            self._redraw_connections()
            self._save()
            if self.selected_id == conn["to"]:
                self._rebuild_sources_editor()
            self.page.update()

    # ============================================================
    # 节点增删 / 选中 / 编辑
    # ============================================================
    def _on_add_card(self, e):
        if not self.wf_id:
            self._show_snack("请先新建或选择工作流", ft.Colors.ORANGE_600)
            return
        cid = database.new_id()
        n = len(self.cards)
        left = 100 + (n % 5) * 60
        top = 80 + (n % 5) * 60
        card = {"id": cid, "name": "新节点", "prompt": "",
                "left": float(left), "top": float(top)}
        self.cards.append(card)
        self.card_index[cid] = card
        self._add_node_view(card)
        self._select_card(cid)
        self._redraw_connections()
        self._save()
        self.page.update()

    def _on_delete_card(self, e):
        cid = self.selected_id
        if not cid:
            return

        def do_delete(ev):
            self.cards = [c for c in self.cards if c["id"] != cid]
            self.connections = [c for c in self.connections
                                if c["from"] != cid and c["to"] != cid]
            v = self.node_views.pop(cid, None)
            self.run_status.pop(cid, None)
            if v and v["gesture"] in self.canvas_stack.controls:
                self.canvas_stack.controls.remove(v["gesture"])
            self.card_index.pop(cid, None)
            self.selected_id = None
            self._show_editor_placeholder()
            self._rebuild_conn_list()
            self._redraw_connections()
            self._save()
            self.page.update()
            self._show_snack("节点已删除", ft.Colors.GREEN_400)

        show_modal(page=self.page, title="删除节点？",
                   body=ft.Text(f"确定删除「{self.card_index.get(cid, {}).get('name', cid)}」？"
                                "相关连线也会一并移除。",
                                size=13, color=theme.TEXT_SECONDARY),
                   actions=[("取消", None),
                            ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400))])
        self.page.update()

    def _select_card(self, cid):
        # 点节点时若右侧节点设置面板收起则自动展开（与工具栏「⚙ 节点设置」按钮状态同步）
        if not self.inspector_panel.visible:
            self.inspector_panel.visible = True
            self._set_inspector_btn_active(True)
        # 旧选中节点：仅按运行状态恢复外观，不要清掉它的运行结果灯
        old = self.selected_id
        if old and old != cid and old in self.node_views:
            self._refresh_node_appearance(old)
        self.selected_id = cid
        self._refresh_node_appearance(cid)   # 选中态主色边框
        self.run_sel_btn.disabled = False
        self.run_sel_btn.opacity = 1
        # 填充编辑器
        card = self.card_index.get(cid)
        if card:
            self.editor_name.value = card.get("name", "")
            self.editor_prompt.value = card.get("prompt", "")
        self._rebuild_sources_editor()
        self.editor_placeholder.visible = False
        self.editor_card.visible = True
        self.page.update()

    def _show_editor_placeholder(self):
        self.selected_id = None
        self.run_sel_btn.disabled = True
        self.run_sel_btn.opacity = 0.5
        self.editor_placeholder.visible = True
        self.editor_card.visible = False
        self._update()

    def _update(self):
        """安全刷新：root 未挂到页面前（__init__ 阶段）不调用 page.update。"""
        if self._attached:
            self.page.update()

    def _set_inspector_btn_active(self, active):
        """同步「⚙ 节点设置」按钮的高亮态：展开=主色填充白字，收起=描边灰底。"""
        if active:
            self.inspector_btn.bgcolor = theme.MAIN_COLOR
            self.inspector_btn.content.color = ft.Colors.WHITE
        else:
            self.inspector_btn.bgcolor = theme.BG_SIDEBAR
            self.inspector_btn.content.color = theme.TEXT_PRIMARY

    def _toggle_inspector_panel(self, e):
        """工具栏「⚙ 节点设置」按钮 / 面板内收起按钮：展开或收起右侧节点设置面板。"""
        self.inspector_panel.visible = not self.inspector_panel.visible
        self._set_inspector_btn_active(self.inspector_panel.visible)
        self.page.update()

    def _rebuild_sources_editor(self):
        self.editor_sources_col.controls.clear()
        cid = self.selected_id
        if not cid:
            return
        others = [c for c in self.cards if c["id"] != cid]
        if not others:
            self.editor_sources_col.controls.append(ft.Text(
                "暂无其他节点可作为来源", size=11, color=theme.TEXT_SECONDARY))
            return
        for c in others:
            has = any(conn["from"] == c["id"] and conn["to"] == cid
                      for conn in self.connections)
            cb = ft.Checkbox(
                label=c.get("name", c["id"]), value=has,
                on_change=lambda e, src=c["id"]: self._on_toggle_source(src, e.control.value),
            )
            self.editor_sources_col.controls.append(cb)

    def _on_toggle_source(self, src_id, checked):
        cid = self.selected_id
        if not cid:
            return
        if checked:
            # 新增连线 src -> cid（去重）
            if not any(conn["from"] == src_id and conn["to"] == cid
                       for conn in self.connections):
                self.connections.append({"from": src_id, "to": cid, "condition": ""})
        else:
            self.connections = [c for c in self.connections
                                if not (c["from"] == src_id and c["to"] == cid)]
        self._update_sources_label(cid)
        self._rebuild_conn_list()
        self._redraw_connections()
        self._save()
        self.page.update()

    def _on_name_change(self, e):
        cid = self.selected_id
        if not cid:
            return
        self.card_index[cid]["name"] = self.editor_name.value or "节点"
        v = self.node_views.get(cid)
        if v:
            v["name_text"].value = self.card_index[cid]["name"]
        # 连线列表里的名称也要更新
        self._rebuild_conn_list()
        self._save()
        self.page.update()

    def _on_prompt_change(self, e):
        cid = self.selected_id
        if not cid:
            return
        self.card_index[cid]["prompt"] = self.editor_prompt.value or ""
        v = self.node_views.get(cid)
        if v:
            v["preview"].value = (self.editor_prompt.value or "")[:42] or "（未设置提示词）"
        self._save()
        self.page.update()

    # ============================================================
    # 拖拽：GestureDetector.on_pan_update 实时跟手（节点自己移动）
    # ============================================================
    def _on_pan_update(self, e, g, cid):
        """拖拽过程中实时跟手：节点本身随指针移动，连线同步实时重绘。"""
        ld = e.local_delta
        if ld is None:
            return
        left = g.left + ld.x
        top = g.top + ld.y
        left = max(0, min(CANVAS_W - NODE_W, left))
        top = max(0, min(CANVAS_H - NODE_H, top))
        g.left = left
        g.top = top
        self.card_index[cid]["left"] = left
        self.card_index[cid]["top"] = top
        # 实时重绘连线（被拖节点相连的线会跟着走），并刷新节点本体位置
        self._redraw_connections()
        g.update()
        self.canvas_paint.update()

    def _on_pan_end(self, cid):
        """松手：位置已在移动中同步，这里落库即可。"""
        self._save()

    # ============================================================
    # 保存
    # ============================================================
    def _save(self):
        if not self.wf_id:
            return
        database.save_workflow(self.wf_id, self.wf_name or "新工作流",
                               self.cards, self.connections)

    def _save_and_toast(self):
        self._save()
        self._show_snack("已保存", ft.Colors.GREEN_400)

    # ============================================================
    # 运行
    # ============================================================
    def _on_run(self, e):
        if not self.wf_id:
            self._show_snack("请先选择工作流", ft.Colors.ORANGE_600)
            return
        # 先保存最新数据
        self._save()
        # 清运行状态
        self.result_views = {}
        self.result_col.controls.clear()
        for cid in self.node_views:
            self._update_node_status(cid, "waiting")
        self.page.update()
        self._show_snack("工作流开始运行…", ft.Colors.BLUE_400)
        workflow_engine.execute_workflow(self.wf_id, on_update=self._on_run_update)

    def _on_run_update(self, info):
        # 引擎在后台线程回调，交主线程刷新
        self.page.run_task(self._apply_run_update, info)

    async def _apply_run_update(self, info):
        if "steps" in info:
            for s in info["steps"]:
                cid = s.get("card_id")
                status = s.get("status", "waiting")
                self._update_node_status(cid, status)
                self._set_result(cid, s.get("output", ""), status)
        if info.get("error"):
            self._show_snack("⚠️ " + str(info["error"])[:120], ft.Colors.ORANGE_600)
        if info.get("finished"):
            self._show_snack("工作流执行完成 ✓", ft.Colors.GREEN_400)
        self.page.update()

    def _on_run_selected(self, e):
        cid = self.selected_id
        if not cid:
            self._show_snack("请先选中一个节点", ft.Colors.ORANGE_600)
            return
        self._save()
        self._single_cid = cid        # 锁定本次流式目标，避免中途切节点串味
        self._single_buf = ""
        self._update_node_status(cid, "running")
        self._set_result(cid, "（流式生成中…）", "running")
        self.page.update()
        workflow_engine.execute_single_card(
            self.wf_id, cid,
            on_chunk=self._on_single_chunk,
            on_done=self._on_single_done,
        )

    def _on_single_chunk(self, text):
        self._single_buf += text
        self.page.run_task(self._flush_single)

    async def _flush_single(self):
        cid = self._single_cid
        if cid:
            self._set_result(cid, self._single_buf, "running")
        self.page.update()

    def _on_single_done(self, full, err):
        if err:
            self.page.run_task(self._finish_single, None, str(err))
        else:
            self.page.run_task(self._finish_single, full, None)

    async def _finish_single(self, full, err):
        cid = self._single_cid
        if not cid:
            return
        if err:
            self._update_node_status(cid, "failed")
            self._set_result(cid, "❌ " + err, "failed")
        else:
            self._update_node_status(cid, "done")
            self._set_result(cid, full or "", "done")
        self.page.update()

    def _set_result(self, cid, text, status):
        name = self.card_index.get(cid, {}).get("name", cid)
        color = STATUS_COLOR.get(status, theme.TEXT_PRIMARY)
        if cid not in self.result_views:
            ctrl = ft.Text(size=12, color=theme.TEXT_PRIMARY,
                           selectable=True, value="")
            self.result_views[cid] = ctrl
            self.result_col.controls.append(ctrl)
        prefix = {"running": "● 执行中", "done": "✓ 完成",
                  "failed": "✗ 失败", "waiting": "○ 等待"}.get(status, "·")
        self.result_views[cid].value = f"【{name}】{prefix}\n{text}\n"
        self.result_views[cid].color = color

    # ============================================================
    # 工具
    # ============================================================
    def _show_snack(self, text, color=None):
        _modal_show_snack(self.page, text, color)


def build_workflow_canvas_view(page: ft.Page):
    """构建节点式工作流画布页面，返回最外层 Container。"""
    canvas = WorkflowCanvas(page)
    canvas._attached = True   # root 已构造完毕，后续刷新可安全调用 page.update
    return canvas.root
