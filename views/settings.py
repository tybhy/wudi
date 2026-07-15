"""无敌 AI — 设置页面

包含：模型设置、外观设置、智能体管理、数据管理、系统设置。

技能（Skill 插件）的管理已统一收进左侧「⚡ 技能」导航页。

注意：本页面不再使用 Flet 的 FilePicker（文件选择器控件）。
原因：Flet 0.85.x 的 Flutter 桌面前端存在控件注册时序问题，
在设置页面首次创建 FilePicker 会导致"Unknown control: FilePicker"错误，
并连带导致其他对话框（如"新建对话"）无法响应。
替代方案：使用 Python 内置 tkinter 库调用 Windows 原生文件对话框，
完全不依赖 page.overlay（页面覆盖层），不会破坏 Flet 内部状态。
"""

import flet as ft
import os
import json
import shutil
import theme
import database
import resource_loader
from utils.tk_dialogs import tk_select_file, tk_save_file
from components.modal import show_snack as _modal_show_snack, show_modal
from components.avatar import build_avatar_grid, pick_and_upload_avatar


# 模型预设列表
MODEL_PRESETS = {
    "deepseek-chat": {"label": "DeepSeek 对话模型", "api_url": "https://api.deepseek.com/v1"},
    "deepseek-reasoner": {"label": "DeepSeek 推理模型", "api_url": "https://api.deepseek.com/v1"},
    "qwen-plus": {"label": "通义千问 Plus", "api_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "qwen-max": {"label": "通义千问 Max", "api_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "glm-4": {"label": "智谱 GLM-4", "api_url": "https://open.bigmodel.cn/api/paas/v4"},
    "custom": {"label": "自定义模型", "api_url": ""},
}


_tk_select_file = tk_select_file


def _tk_save_file(file_types, title="保存文件", default_name=""):
    """弹出 Windows 原生保存文件对话框（默认 .zip 扩展名）。"""
    return tk_save_file(file_types, title=title, default_name=default_name, defaultextension=".zip")


def build_settings_view(page: ft.Page):
    """构建设置页面"""

    current_model = database.get_setting("model_name", "deepseek-chat")
    current_api_url = database.get_setting("api_url", "https://api.deepseek.com/v1")
    current_api_key = database.get_setting("api_key", "")
    current_temperature = float(database.get_setting("temperature", "0.7"))
    current_context = database.get_setting("context_length", "20")
    current_assistant_prompt = database.get_setting("assistant_prompt", "你是一个全能的AI助手，名叫'无敌'。")
    current_assistant_avatar = database.get_setting("assistant_avatar", "assistant.png")

    def show_snack(text, color=None):
        # 复用公共 SnackBar 实现（两步 update 规避 Flet 0.85.3 不弹出）
        _modal_show_snack(page, text, color, duration=3000)

    def _ensure_dir(path):
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=True)

    # ================================================================
    # 1. 模型设置
    # ================================================================

    model_dropdown = ft.Dropdown(
        value=current_model,
        options=[ft.dropdown.Option(key=k, text=v["label"]) for k, v in MODEL_PRESETS.items()],
        border_radius=8, width=300,
    )

    api_url_field = ft.TextField(
        value=current_api_url, border_radius=8, width=400,
        label="API 地址（应用程序接口网址）",
    )
    api_key_field = ft.TextField(
        value=current_api_key, border_radius=8, width=400,
        label="API Key（密钥）", password=True, can_reveal_password=True,
    )
    temperature_slider = ft.Slider(
        value=current_temperature, min=0, max=2, divisions=20, label="{value}", width=300,
    )
    context_field = ft.TextField(
        value=current_context, border_radius=8, width=80,
        hint_text="轮数",
    )
    context_window_field = ft.TextField(
        value=database.get_setting("context_window", "64000"), border_radius=8, width=120,
        hint_text="token", label="上下文上限",
    )
    connection_status = ft.Text("", size=13, color=theme.TEXT_SECONDARY)
    temp_text = ft.Text(f"{current_temperature:.1f}", width=30)

    model_dropdown.on_change = lambda e: on_model_change(e.control.value)
    api_url_field.on_change = lambda e: database.set_setting("api_url", e.control.value)
    api_key_field.on_change = lambda e: database.set_setting("api_key", e.control.value)
    context_field.on_change = lambda e: database.set_setting("context_length", e.control.value)
    context_window_field.on_change = lambda e: database.set_setting("context_window", e.control.value)

    def on_temp_change(e):
        database.set_setting("temperature", str(e.control.value))
        temp_text.value = f"{e.control.value:.1f}"
        page.update()

    temperature_slider.on_change = on_temp_change

    def on_model_change(model_name):
        preset = MODEL_PRESETS.get(model_name, {})
        if preset.get("api_url"):
            api_url_field.value = preset["api_url"]
        database.set_setting("model_name", model_name)
        database.set_setting("api_url", api_url_field.value or "")
        page.update()

    def test_connection(e):
        url = api_url_field.value.strip()
        key = api_key_field.value.strip()
        if not url or not key:
            connection_status.value = "请填写 API 地址和 Key"
            connection_status.color = ft.Colors.RED_400
            page.update()
            return
        connection_status.value = "正在测试连接..."
        connection_status.color = theme.TEXT_SECONDARY
        test_btn.disabled = True
        page.update()

        _status = connection_status
        _btn = test_btn

        def _do_test():
            result = None
            try:
                import requests
                resp = requests.post(
                    f"{url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={"model": model_dropdown.value, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 5},
                    timeout=10,
                )
                if resp.status_code == 200:
                    result = ("连接成功！", ft.Colors.GREEN_400)
                else:
                    err_msg = str(resp.json().get('error', {}).get('message', resp.text))[:60]
                    result = (f"连接失败：{err_msg}", ft.Colors.RED_400)
            except Exception as ex:
                result = (f"连接失败：{str(ex)[:60]}", ft.Colors.RED_400)

            if result:
                msg, color = result
                _status.value = msg
                _status.color = color
            _btn.disabled = False
            page.update()

        import threading
        threading.Thread(target=_do_test, daemon=True).start()

    test_btn = ft.ElevatedButton("🔗 测试连接",
        style=ft.ButtonStyle(bgcolor=theme.MAIN_COLOR, color=ft.Colors.WHITE))
    test_btn.on_click = test_connection

    model_section = ft.Container(
        content=ft.Column([
            ft.Text("模型设置", size=18, weight=ft.FontWeight.W_500),
            ft.Container(height=12),
            ft.Row([ft.Text("模型：", width=80), model_dropdown]),
            ft.Container(height=8),
            ft.Row([ft.Text("API 地址：", width=80), api_url_field]),
            ft.Container(height=8),
            ft.Row([ft.Text("API Key：", width=80), api_key_field]),
            ft.Container(height=8),
            ft.Row([ft.Text("温度：", width=80), temperature_slider, temp_text]),
            ft.Container(height=8),
            ft.Row([ft.Text("上下文：", width=80), context_field, ft.Text("轮")]),
            ft.Container(height=8),
            ft.Row([ft.Text("上下文上限：", width=80), context_window_field,
                    ft.Text("token（按模型填，如 deepseek 64000、qwen 32000）", size=12, color=theme.TEXT_SECONDARY)]),
            ft.Container(height=12),
            ft.Row([test_btn, connection_status], spacing=12),
        ]),
        padding=20, bgcolor=theme.BG_WHITE, border_radius=theme.CARD_RADIUS,
        margin=ft.Margin(top=None, right=None, left=None, bottom=12),
    )

    # ================================================================
    # 1.5 多模型同屏对比 · 模型管理
    # （单一表单 + 下拉选择：默认展示连好的 deepseek，切下拉时表单内容直接变）
    # ================================================================

    compare_models_container = ft.Container()  # 占位，下面 rebuild 填充内容

    # --- 固定表单控件（窗口不变，切换模型时只改内容）---
    cmp_name = ft.TextField(label="名称", border_radius=8, width=320)
    cmp_model = ft.Dropdown(
        label="模型",
        options=[ft.dropdown.Option(key=k, text=v["label"]) for k, v in MODEL_PRESETS.items()],
        border_radius=8, width=320,
    )
    cmp_url = ft.TextField(label="API 地址", border_radius=8, width=420,
                           hint_text="留空则复用『模型设置』里的全局地址")
    cmp_key = ft.TextField(label="API Key", password=True, can_reveal_password=True,
                           border_radius=8, width=420,
                           hint_text="留空则复用『模型设置』里的全局 Key")
    cmp_temp = ft.Slider(min=0, max=2, divisions=20, label="{value}", width=280)
    cmp_temp_text = ft.Text("0.7", width=30)
    cmp_enabled = ft.Switch(label="启用（参与同屏对比）", active_color=theme.MAIN_COLOR)
    cmp_selector = ft.Dropdown(label="", border_radius=8, width=340)

    _loading_flag = False  # 程序切换模型时临时屏蔽 on_change，避免递归

    def _global_vals():
        return (
            database.get_setting("api_url", "https://api.deepseek.com/v1"),
            database.get_setting("api_key", ""),
            database.get_setting("model_name", "deepseek-chat"),
        )

    def _norm_save(val, gval):
        """与全局一致的字段视为『跟随全局』存空，否则存具体值。"""
        v = (val or "").strip()
        if v and v == (gval or "").strip():
            return ""
        return v

    def _load_model_into_form(mid):
        nonlocal _loading_flag
        models = database.get_all_models()
        m = next((x for x in models if x["id"] == mid), None)
        if m is None:
            return
        _loading_flag = True
        g_url, g_key, g_model = _global_vals()
        cmp_name.value = m["name"]
        cmp_model.value = m["model_name"] if m["model_name"] in MODEL_PRESETS else "custom"
        cmp_url.value = m["api_url"] or g_url        # 空字段显示全局值，能看到连好的 deepseek
        cmp_key.value = m["api_key"] or ""           # Key 不显示明文，留空=跟随全局
        cmp_temp.value = float(m["temperature"]) if m["temperature"] is not None else 0.7
        cmp_temp_text.value = f"{cmp_temp.value:.1f}"
        cmp_enabled.value = bool(m["enabled"])
        cmp_selector.value = mid
        _loading_flag = False
        # 构造阶段（未加入页面）访问 .page 会抛 RuntimeError，跳过即可
        try:
            _ = compare_models_container.page
            page.update()
        except RuntimeError:
            pass

    def _save_current():
        mid = cmp_selector.value
        if not mid:
            return
        g_url, g_key, g_model = _global_vals()
        database.update_model(
            mid,
            name=cmp_name.value.strip() or "未命名模型",
            model_name=_norm_save(cmp_model.value, g_model) or "custom",
            api_url=_norm_save(cmp_url.value, g_url),
            api_key=_norm_save(cmp_key.value, g_key),
            temperature=cmp_temp.value,
            enabled=1 if cmp_enabled.value else 0,
        )

    def _rebuild_selector(select_id=None):
        models = database.get_all_models()
        cmp_selector.options = [ft.dropdown.Option(key=x["id"], text=x["name"]) for x in models]
        if select_id is None and models:
            select_id = models[0]["id"]  # 默认选中第一条（主模型默认 = 连好的 deepseek）
        _load_model_into_form(select_id)

    cmp_name.on_change = lambda e: _save_current()
    cmp_model.on_change = lambda e: _save_current()
    cmp_url.on_change = lambda e: _save_current()
    cmp_key.on_change = lambda e: _save_current()
    cmp_enabled.on_change = lambda e: _save_current()

    def _on_temp(e):
        cmp_temp_text.value = f"{e.control.value:.1f}"
        _save_current()
        try:
            _ = compare_models_container.page
            page.update()
        except RuntimeError:
            pass
    cmp_temp.on_change = _on_temp

    def _on_select(e):
        if _loading_flag:
            return
        _load_model_into_form(e.control.value)
    cmp_selector.on_change = _on_select

    def _add_model(e=None):
        new_id = database.add_model("新模型", "", "", "custom", 0.7)
        _rebuild_selector(select_id=new_id)  # 新模型自动进下拉并选中
        try:
            _ = compare_models_container.page
            page.update()
        except RuntimeError:
            pass

    add_btn = ft.ElevatedButton("＋ 添加模型",
        style=ft.ButtonStyle(bgcolor=theme.MAIN_COLOR, color=ft.Colors.WHITE))
    add_btn.on_click = _add_model

    def _confirm_delete_model(mid):
        def do_del(e):
            database.delete_model(mid)
            _rebuild_selector()  # 删后回退选中第一条
            try:
                _ = compare_models_container.page
                page.update()
            except RuntimeError:
                pass
        show_modal(
            page, title="删除该对比模型？",
            body=ft.Text("删除后不可恢复。", size=13, color=theme.TEXT_SECONDARY),
            actions=[("取消", None),
                     ("删除", do_del, ft.ButtonStyle(color=ft.Colors.RED_400))],
        )

    del_btn = ft.IconButton(ft.Text("🗑", size=18), tooltip="删除当前选中的模型",
                            on_click=lambda e: _confirm_delete_model(cmp_selector.value))

    def rebuild_compare_models():
        _rebuild_selector()
        inner = ft.Column([
            ft.Text("多模型同屏对比 · 模型管理", size=16, weight=ft.FontWeight.W_500),
            ft.Text("开启对比模式后，在任意对话的『对话设置』里打开『多模型同屏对比』开关，"
                    "发送一条消息就会同时问下方所有『已启用』的模型，左右分屏看谁答得好。",
                    size=12, color=theme.TEXT_SECONDARY),
            ft.Container(height=10),
            ft.Row([ft.Text("选择对比模型：", width=120), cmp_selector, add_btn, del_btn], spacing=8),
            ft.Container(height=10),
            ft.Container(
                content=ft.Column([
                    ft.Row([ft.Text("名称：", width=80), cmp_name], spacing=8),
                    ft.Container(height=8),
                    ft.Row([ft.Text("模型：", width=80), cmp_model], spacing=8),
                    ft.Container(height=8),
                    ft.Row([ft.Text("API 地址：", width=80), cmp_url], spacing=8),
                    ft.Container(height=8),
                    ft.Row([ft.Text("API Key：", width=80), cmp_key], spacing=8),
                    ft.Container(height=8),
                    ft.Row([ft.Text("温度：", width=80), cmp_temp, cmp_temp_text], spacing=8),
                    ft.Container(height=8),
                    ft.Row([cmp_enabled], spacing=8),
                ]),
                padding=16, border_radius=theme.CARD_RADIUS, bgcolor="#F0F4F8",
                margin=ft.Margin(bottom=8, top=None, left=None, right=None),
            ),
        ], spacing=0)
        compare_models_container.content = inner
        try:
            _ = compare_models_container.page
            page.update()
        except RuntimeError:
            pass

    rebuild_compare_models()

    # ================================================================
    # 2. 外观设置（使用 tkinter 原生文件对话框，不用 FilePicker）
    # ================================================================

    home_bg_text = ft.Text(
        "未设置（使用纯白）" if not resource_loader.load_image("backgrounds", "home_bg.png")
        else resource_loader.load_image("backgrounds", "home_bg.png"),
        size=13, color=theme.TEXT_SECONDARY,
    )
    chat_bg_text = ft.Text(
        "未设置（使用纯白）" if not resource_loader.load_image("backgrounds", "chat_bg.png")
        else resource_loader.load_image("backgrounds", "chat_bg.png"),
        size=13, color=theme.TEXT_SECONDARY,
    )

    def _copy_bg(src_path, bg_type):
        filename = f"{bg_type}.png"
        dst = os.path.join("resources", "backgrounds", filename)
        _ensure_dir(os.path.dirname(dst))
        shutil.copy2(src_path, dst)
        return dst

    def pick_home_bg(e):
        path = _tk_select_file(
            [("图片文件", "*.png"), ("图片文件", "*.jpg"), ("图片文件", "*.jpeg")],
            title="选择首页背景图",
        )
        if path:
            home_bg_text.value = _copy_bg(path, "home_bg")
            show_snack("背景图已更新", ft.Colors.GREEN_400)
            page.update()

    def pick_chat_bg(e):
        path = _tk_select_file(
            [("图片文件", "*.png"), ("图片文件", "*.jpg"), ("图片文件", "*.jpeg")],
            title="选择聊天背景图",
        )
        if path:
            chat_bg_text.value = _copy_bg(path, "chat_bg")
            show_snack("背景图已更新", ft.Colors.GREEN_400)
            page.update()

    def reset_bg(name, text_widget):
        path = os.path.join("resources", "backgrounds", f"{name}.png")
        if os.path.exists(path):
            os.remove(path)
        text_widget.value = "未设置（使用纯白）"
        page.update()

    pick_home_btn = ft.ElevatedButton("选择图片")
    pick_home_btn.on_click = pick_home_bg
    reset_home_btn = ft.TextButton("恢复默认")
    reset_home_btn.on_click = lambda e: reset_bg("home_bg", home_bg_text)

    pick_chat_btn = ft.ElevatedButton("选择图片")
    pick_chat_btn.on_click = pick_chat_bg
    reset_chat_btn = ft.TextButton("恢复默认")
    reset_chat_btn.on_click = lambda e: reset_bg("chat_bg", chat_bg_text)

    appearance_section = ft.Container(
        content=ft.Column([
            ft.Text("外观设置", size=18, weight=ft.FontWeight.W_500),
            ft.Container(height=12),
            ft.Row([ft.Text("首页背景：", width=100), home_bg_text, pick_home_btn, reset_home_btn]),
            ft.Container(height=8),
            ft.Row([ft.Text("聊天背景：", width=100), chat_bg_text, pick_chat_btn, reset_chat_btn]),
        ]),
        padding=20, bgcolor=theme.BG_WHITE, border_radius=theme.CARD_RADIUS,
        margin=ft.Margin(top=None, right=None, left=None, bottom=12),
    )

    # ================================================================
    # 3. 智能体管理
    # ================================================================

    agent_avatars = resource_loader.list_agents() or ["assistant.png", "default.png"]
    selected_avatar = [current_assistant_avatar]

    avatar_row = ft.Row([], spacing=8)
    assistant_prompt_field = ft.TextField(
        value=current_assistant_prompt, multiline=True, min_lines=3, max_lines=8,
        border_radius=8, width=500, label="助手人设（系统提示词）",
    )
    assistant_prompt_field.on_change = lambda e: database.set_setting("assistant_prompt", e.control.value)

    def build_avatar_selector():
        build_avatar_grid(avatar_row, agent_avatars, selected_avatar, select_avatar,
                          size=48, show_name=True, border_radius=12)

    def select_avatar(afile):
        selected_avatar[0] = afile
        database.set_setting("assistant_avatar", afile)
        build_avatar_selector()
        page.update()

    def upload_avatar(e):
        """弹出文件对话框选择图片，复制到 resources/agents/ 目录（复用公共头像上传）"""
        filename = pick_and_upload_avatar()
        if not filename:
            return
        # 重新加载头像列表
        nonlocal agent_avatars
        agent_avatars = resource_loader.list_agents() or ["assistant.png", "default.png"]
        # 自动选中新上传的头像
        select_avatar(filename)

    upload_avatar_btn = ft.ElevatedButton("📤 上传头像")
    upload_avatar_btn.on_click = upload_avatar

    build_avatar_selector()

    agent_section = ft.Container(
        content=ft.Column([
            ft.Text("智能体管理", size=18, weight=ft.FontWeight.W_500),
            ft.Container(height=12),
            ft.Text("助手头像：", size=14), avatar_row,
            ft.Container(height=8),
            upload_avatar_btn,
            ft.Container(height=16), assistant_prompt_field,
        ]),
        padding=20, bgcolor=theme.BG_WHITE, border_radius=theme.CARD_RADIUS,
        margin=ft.Margin(top=None, right=None, left=None, bottom=12),
    )


    # ================================================================
    # 5. 数据管理（使用 tkinter 原生文件对话框）
    # ================================================================

    def export_data(e):
        path = _tk_save_file(
            [("ZIP 压缩文件", "*.zip")],
            title="导出数据到...",
            default_name="wudi_backup.zip",
        )
        if path:
            database.export_data(path)
            show_snack("数据已导出", ft.Colors.GREEN_400)
            page.update()

    def import_data(e):
        path = _tk_select_file(
            [("ZIP 压缩文件", "*.zip")],
            title="选择备份文件",
        )
        if path:
            database.import_data(path)
            show_snack("数据导入成功！请重启程序", ft.Colors.GREEN_400)
            page.update()

    clear_confirm_panel = ft.Container(visible=False, padding=0)

    def clear_all_data(e):
        def do_clear(ee):
            database.backup_db()
            db_path = os.path.join("data", "wudi.db")
            if os.path.exists(db_path):
                os.remove(db_path)
            database.init_db()
            show_snack("所有数据已清空")
            clear_confirm_panel.visible = False
            page.update()

        confirm_btn = ft.ElevatedButton("确认清空",
            style=ft.ButtonStyle(bgcolor=ft.Colors.RED_400, color=ft.Colors.WHITE),
            on_click=do_clear)
        cancel_btn = ft.TextButton("取消",
            on_click=lambda ee: hide_clear_confirm())

        clear_confirm_panel.content = ft.Container(
            content=ft.Column([
                ft.Text("确认清空所有数据？此操作不可恢复！所有对话记录、工作流、设置都将被清空。",
                        size=14, color=theme.TEXT_PRIMARY),
                ft.Row([cancel_btn, confirm_btn], spacing=8),
            ]),
            padding=16, border_radius=theme.CARD_RADIUS,
            bgcolor="#FFF3F0",
            border=ft.Border(top=ft.BorderSide(1, ft.Colors.RED_200),
                             left=ft.BorderSide(1, ft.Colors.RED_200),
                             right=ft.BorderSide(1, ft.Colors.RED_200),
                             bottom=ft.BorderSide(1, ft.Colors.RED_200)),
        )
        clear_confirm_panel.visible = True
        page.update()

    def hide_clear_confirm():
        clear_confirm_panel.visible = False
        page.update()

    export_btn = ft.ElevatedButton("导出所有数据")
    export_btn.on_click = export_data
    import_btn = ft.ElevatedButton("导入数据")
    import_btn.on_click = import_data
    clear_btn = ft.ElevatedButton("清空所有数据", style=ft.ButtonStyle(bgcolor=ft.Colors.RED_50, color=ft.Colors.RED_400))
    clear_btn.on_click = clear_all_data

    data_section = ft.Container(
        content=ft.Column([
            ft.Text("数据管理", size=18, weight=ft.FontWeight.W_500),
            ft.Container(height=12),
            ft.Row([export_btn, import_btn]),
            ft.Container(height=12),
            clear_btn,
            ft.Text("清空前请先导出备份", size=12, color=theme.TEXT_SECONDARY),
            ft.Container(height=8),
            clear_confirm_panel,
        ]),
        padding=20, bgcolor=theme.BG_WHITE, border_radius=theme.CARD_RADIUS,
        margin=ft.Margin(top=None, right=None, left=None, bottom=12),
    )

    # ================================================================
    # 6. 系统设置
    # ================================================================

    startup_switch = ft.Switch(
        value=database.get_setting("auto_start", "false") == "true",
        active_color=theme.MAIN_COLOR,
    )
    startup_switch.on_change = lambda e: database.set_setting("auto_start", str(e.control.value).lower())

    def create_desktop_shortcut(e):
        """在桌面创建 无敌.exe 的快捷方式"""
        import sys
        from win32com.client import Dispatch

        exe_path = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
        if not getattr(sys, "frozen", False):
            show_snack("请先打包成 exe 再创建快捷方式（源码不支持）", ft.Colors.ORANGE_400)
            return

        try:
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            shortcut_path = os.path.join(desktop, "无敌AI.lnk")
            shell = Dispatch("WScript.Shell")
            shortcut = shell.CreateShortcut(shortcut_path)
            shortcut.TargetPath = exe_path
            shortcut.WorkingDirectory = os.path.dirname(exe_path)
            shortcut.Description = "无敌 AI"
            shortcut.Save()
            show_snack("桌面快捷方式已创建！", ft.Colors.GREEN_400)
        except Exception as ex:
            show_snack(f"创建失败：{str(ex)[:80]}", ft.Colors.RED_400)

    shortcut_btn = ft.ElevatedButton(
        "🔗 创建桌面快捷方式",
        style=ft.ButtonStyle(bgcolor=theme.MAIN_COLOR, color=ft.Colors.WHITE),
    )
    shortcut_btn.on_click = create_desktop_shortcut

    system_section = ft.Container(
        content=ft.Column([
            ft.Text("系统设置", size=18, weight=ft.FontWeight.W_500),
            ft.Container(height=12),
            ft.Row([ft.Text("开机自启：", width=100), startup_switch]),
            ft.Container(height=12),
            ft.Row([shortcut_btn]),
        ]),
        padding=20, bgcolor=theme.BG_WHITE, border_radius=theme.CARD_RADIUS,
        margin=ft.Margin(top=None, right=None, left=None, bottom=12),
    )

    # ================================================================
    # 7. 译球（悬浮翻译）设置已移出主设置页
    #    改在工作区「小应用」卡片上的 ⚙ 按钮打开译球自己的设置弹窗，
    #    方便每个小应用独立管理自己的 API 与参数。
    # ================================================================

    # ================================================================
    # 组装
    # ================================================================

    return ft.Column(
        [
            ft.Text("⚙ 设置", size=24, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY),
            ft.Container(height=16),
            model_section, compare_models_container, appearance_section, agent_section,
            data_section, system_section,
        ],
        scroll=ft.ScrollMode.AUTO, spacing=0, expand=True,
    )
