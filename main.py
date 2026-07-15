"""无敌 AI — 主入口

启动 Flet 应用，初始化数据库，创建侧边栏 + 内容区布局，处理页面路由。
"""

import sys
import os

# === 修复双击 EXE 时 uvicorn 日志崩溃 ===
# console=False 打包后 sys.stdout / sys.stderr 为 None，
# uvicorn 初始化日志时会调用 .isatty() 导致崩溃。
# 在 import flet（会间接触发 uvicorn import）之前重定向。
if sys.stdout is None:
    log_dir = os.path.join(os.path.dirname(sys.executable), 'data', 'logs')
    os.makedirs(log_dir, exist_ok=True)
    sys.stdout = open(os.path.join(log_dir, 'stdout.log'), 'a')
if sys.stderr is None:
    log_dir = os.path.join(os.path.dirname(sys.executable), 'data', 'logs')
    os.makedirs(log_dir, exist_ok=True)
    sys.stderr = open(os.path.join(log_dir, 'stderr.log'), 'a')

# === 路径处理：开发模式 vs PyInstaller onefile 打包模式 ===
if getattr(sys, "frozen", False):
    # PyInstaller 打包后：exe 所在目录（用于 data/ 等可写数据）
    BASE_DIR = os.path.dirname(sys.executable)
    # sys._MEIPASS 是 PyInstaller 临时解压目录（用于 skills/、resources/ 等只读资源）
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = BASE_DIR

os.chdir(BASE_DIR)

# === 自动安装 Flet 桌面客户端 ===
# 如果 exe 旁边有 flet-windows.zip，自动解压到用户缓存目录，
# 避免首次启动从 GitHub 下载（约 95MB，国内下载很慢甚至失败）。
def _ensure_flet_client():
    import zipfile
    import shutil
    from pathlib import Path

    cache_dir = Path.home() / ".flet" / "client" / "flet-desktop-full-0.85.3"
    if cache_dir.exists():
        return  # 已经有了，跳过

    # 查找客户端压缩包：先查 exe 旁边，再查打包进 exe 的资源目录（_MEIPASS），最后查开发目录
    zip_paths = [
        os.path.join(BASE_DIR, "flet-windows.zip"),
        os.path.join(BUNDLE_DIR, "flet-windows.zip"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "flet-windows.zip"),
    ]
    zip_path = None
    for p in zip_paths:
        if os.path.exists(p):
            zip_path = p
            break

    if not zip_path:
        # 没有本地压缩包，让 flet_desktop 自己去 GitHub 下载
        return

    print("正在安装桌面客户端（首次启动需要几十秒）...", flush=True)
    tmp_dir = None
    try:
        tmp_dir = cache_dir.parent / f"{cache_dir.name}.tmp"
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(zip_path, 'r') as zf:
            zf.extractall(str(tmp_dir))
        tmp_dir.rename(cache_dir)
        print("桌面客户端安装完成", flush=True)
    except Exception as e:
        print(f"桌面客户端安装失败: {e}", flush=True)
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)

_ensure_flet_client()

import flet as ft


def get_resource_path(relative_path):
    """
    获取资源的真实路径。

    PyInstaller onefile 模式下，resources/ 和 skills/ 被打包在 exe 内部，
    运行时解压到 sys._MEIPASS（临时目录）。此函数自动查找正确位置。

    查找顺序：开发目录（BUNDLE_DIR）→ exe 所在目录（BASE_DIR）
    """
    # 先尝试打包目录（开发模式或 onefile 临时解压目录）
    path = os.path.join(BUNDLE_DIR, relative_path)
    if os.path.exists(path):
        return path
    # 再尝试 exe 所在目录（用户可能手动放了 resources/ 在 exe 旁边）
    path = os.path.join(BASE_DIR, relative_path)
    return path

import theme
import database
import resource_loader
import logger
from sidebar import Sidebar

# 强制导入 FilePicker，确保 PyInstaller 打包后控件注册表正确加载
# 否则 Flet 前端会报 "Unknown control: FilePicker"
from flet import FilePicker  # noqa: F401

# === 导入各个页面视图 ===
from views.home import build_home_view
from views.about import build_about_view
from views.chat import create_new_conversation, build_chat_view
from views.assistant import build_assistant_view
from views.history import build_history_view
from views.memory import build_memory_view
from views.knowledge import build_knowledge_view
from views.skills_manager import build_skills_view
from views.settings import build_settings_view
from views.workflow_canvas import build_workflow_canvas_view
from splash_screen import build_splash
from components.modal import show_modal


def main(page: ft.Page):
    """Flet 应用主函数"""

    # === 窗口基础设置 ===
    page.title = "无敌AI"
    page.window.width = 1200
    page.window.height = 800
    page.window.min_width = 900
    page.window.min_height = 600
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0

    # === 兼容补丁：ft.Markdown 代码块复制按钮崩溃修复 ===
    # Flet 0.85.3 的 ft.Markdown 渲染代码块时，右上角会自动显示一个"复制"按钮，
    # 点击后内部调用旧 API page.set_clipboard(text)，但 0.85.3 已改为 page.clipboard.set()，
    # 导致 'Page' object has no attribute 'set_clipboard' 崩溃。
    # 这里给 page 打补丁，转发到新 API，让复制按钮正常工作。
    if not hasattr(page, "set_clipboard"):
        def _patched_set_clipboard(text):
            page.clipboard.set(text)
        page.set_clipboard = _patched_set_clipboard

    # === 自定义崩溃报错框：让报错文字可用鼠标选中复制 ===
    # Flet 0.85.3 默认崩溃遮罩（红色屏 "The application encountered an error"）
    # 的文字无法用鼠标选中复制，用户很难把报错发给我。
    # 这里把 page.session.error 换成自定义渲染：在页面上盖一个可选中的报错框，
    # 既能鼠标拖选复制，也有一键「复制报错内容」按钮。
    _orig_session_error = page.session.error

    def _show_crash_overlay(message):
        # 防止重复叠加：先移除旧的崩溃框
        for old in [x for x in page.overlay
                    if getattr(x, "data", None) == "__crash_overlay__"]:
            try:
                page.overlay.remove(old)
            except Exception:
                pass
        msg = message if isinstance(message, str) else str(message)
        copy_btn = ft.Container(
            content=ft.Text("复制报错内容", color=ft.Colors.WHITE, size=13),
            bgcolor=ft.Colors.BLUE,
            padding=ft.Padding(12, 6, 12, 6),
            border_radius=4,
            ink=True,
            on_click=lambda e: page.clipboard.set(msg),
        )
        card = ft.Container(
            width=760,
            max_height=560,
            bgcolor=ft.Colors.WHITE,
            padding=20,
            border_radius=10,
            border=ft.Border(
                left=ft.BorderSide(1, ft.Colors.RED_300),
                top=ft.BorderSide(1, ft.Colors.RED_300),
                right=ft.BorderSide(1, ft.Colors.RED_300),
                bottom=ft.BorderSide(1, ft.Colors.RED_300),
            ),
            content=ft.Column(
                [
                    ft.Text(
                        "⚠️ 程序出错了（鼠标拖选下方文字即可复制，或点「复制报错内容」）",
                        size=15, weight="bold", color=ft.Colors.RED_700,
                    ),
                    copy_btn,
                    ft.Container(
                        content=ft.Text(
                            msg, selectable=True, size=12,
                            color=ft.Colors.RED_900, font_family="monospace",
                        ),
                        expand=True,
                        padding=10,
                        border=ft.Border(
                            left=ft.BorderSide(1, ft.Colors.RED_100),
                            top=ft.BorderSide(1, ft.Colors.RED_100),
                            right=ft.BorderSide(1, ft.Colors.RED_100),
                            bottom=ft.BorderSide(1, ft.Colors.RED_100),
                        ),
                        border_radius=4,
                    ),
                ],
                spacing=10, scroll=ft.ScrollMode.AUTO, expand=True,
            ),
        )
        overlay = ft.Container(
            expand=True,
            bgcolor="rgba(0,0,0,0.35)",
            data="__crash_overlay__",
            content=ft.Column(
                [ft.Row([card], alignment=ft.MainAxisAlignment.CENTER)],
                alignment=ft.MainAxisAlignment.CENTER, expand=True,
            ),
        )
        page.overlay.append(overlay)
        page.update()

    def _custom_session_error(message):
        try:
            _show_crash_overlay(message)
        except Exception:
            # 兜底：自定义渲染失败，仍走 Flet 默认红色崩溃屏，保证至少能看到报错
            _orig_session_error(message)

    page.session.error = _custom_session_error

    # === 真实窗口宽度追踪 ===
    # Flet 0.85.3 下 page.window.width 在窗口被拖大/最大化后回填不可靠，
    # 用 on_resize 事件的真实 e.width 维护一个共享宽度，供历史页精确对齐。
    app_win_w = {"w": int(getattr(page.window, "width", 0) or 1200),
                 "h": int(getattr(page.window, "height", 0) or 800)}

    def _track_window_size(e):
        try:
            if e is not None and getattr(e, "width", 0):
                app_win_w["w"] = e.width
            if e is not None and getattr(e, "height", 0):
                app_win_w["h"] = e.height
        except Exception:
            pass
    page.on_resize = _track_window_size

    # === 窗口关闭：不做拦截，交给操作系统正常关闭 ===
    # 之前用 prevent_close + on_event + destroy + os._exit 的组合
    # 在打包后的 exe 里 Flutter 桌面端事件传递不可靠，导致 × 转圈卡死。
    # 最简单的方案：不拦截，系统关窗口 → Python 进程自然退出。

    # 尝试设置窗口图标（优先 ico，其次 png）
    for icon_name in ["app_icon.ico", "app_icon.png"]:
        icon_path = os.path.join(BUNDLE_DIR, "resources", "app", icon_name)
        if not os.path.exists(icon_path):
            icon_path = os.path.join(BASE_DIR, "resources", "app", icon_name)
        if os.path.exists(icon_path):
            page.window.icon = icon_path
            break

    # === 初始化资源目录（必须先于数据库，因为 data/ 目录需要先创建）===
    resource_loader.ensure_resources()

    # === 初始化数据库 ===
    database.init_db()

    # === 初始化日志系统 ===
    logger.setup_logger()
    lg = logger.get_logger()
    lg.info("无敌启动")

    # 同时输出到 stdout 日志文件（console=False 时有用）
    print("无敌启动完成", flush=True)

    # === 内容区域（右侧主区域） ===
    content_area = ft.Container(
        expand=True,
        bgcolor=theme.BG_WHITE,
    )

    # === 当前页面追踪 ===
    current_page_key = "home"
    active_chat_id = None  # 当前打开的聊天对话 ID

    def open_chat(conv_id):
        """打开聊天窗口（指定对话 ID）"""
        nonlocal active_chat_id
        # 切走旧聊天组件（若正在流式，取消后台线程），避免旧线程继续更新已脱离的控件
        _active = getattr(page, "_active_chat_component", None)
        if _active is not None:
            try:
                _active.dispose()
            except Exception:
                pass
            page._active_chat_component = None
        active_chat_id = conv_id
        sidebar.selected_key = "history"  # 保持历史对话高亮
        content_area.content = build_chat_view(page, conv_id)
        page.update()

    # 暴露给聊天组件内部使用：分支树跳转 / 分叉后打开新对话
    page.open_chat = open_chat

    def switch_page(page_key, conv_id=None):
        """切换右侧内容区到指定页面。

        conv_id 仅用于知识库页：传入时进入「选择模式」（从某对话跳来勾选知识库），
        不传则为普通管理页。
        """
        nonlocal current_page_key, active_chat_id

        # 清除页面级键盘事件（避免聊天页的 Enter 发送在别的页面也生效）
        page.on_keyboard_event = None

        # 离开聊天页：取消后台流式线程，避免旧线程继续更新已脱离页面的旧控件（浪费算力）
        _active = getattr(page, "_active_chat_component", None)
        if _active is not None:
            try:
                _active.dispose()
            except Exception:
                pass
            page._active_chat_component = None
        # 离开历史页：清掉栅格重排回调，避免缩放还触发已脱离页面的 build_grid
        if getattr(page, "_history_build_grid", None) is not None:
            page._history_build_grid = None

        try:
            if page_key == "new_chat":
                # 直接创建对话并打开（不再弹填写表单，设置改在聊天窗口内完成）
                new_id = create_new_conversation(page)
                open_chat(new_id)
                return

            if page_key == "history":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_history_view(page, on_open_chat=open_chat, sidebar=sidebar, app_win_w=app_win_w)
                page.update()
                return

            if page_key == "settings":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_settings_view(page)
                page.update()
                return

            if page_key == "memory":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_memory_view(page)
                page.update()
                return

            if page_key == "knowledge":
                current_page_key = page_key
                active_chat_id = None
                if conv_id:
                    # 选择模式：从某对话跳来勾选知识库，回显已选
                    sel = database.get_conversation_kbs(conv_id)
                    content_area.content = build_knowledge_view(
                        page, picker_conv_id=conv_id, picker_selected=sel)
                else:
                    content_area.content = build_knowledge_view(page)
                page.update()
                return

            if page_key == "skills":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_skills_view(page, sidebar=sidebar)
                page.update()
                return

            if page_key == "workflow":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_workflow_canvas_view(page)
                page.update()
                return

            if page_key == "home":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_home_view()
                page.update()
                return

            if page_key == "assistant":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_assistant_view(page)
                page.update()
                return

            if page_key == "about":
                current_page_key = page_key
                active_chat_id = None
                content_area.content = build_about_view()
                page.update()
                return

        except Exception as ex:
            import traceback
            lg.error(f"切换页面 [{page_key}] 崩溃: {ex}")
            lg.error(traceback.format_exc())
            # 弹窗显示错误（统一用通用模态组件，兼容 Flet 0.85，且可关闭）
            # 错误信息允许鼠标拖选复制，并提供「复制报错内容」一键复制（带完整 traceback）
            tb = traceback.format_exc()
            full_err = f"{str(ex)}\n\n{tb}"
            err_box = ft.Container(
                content=ft.Text(
                    str(ex), selectable=True, size=12,
                    color=ft.Colors.RED_900, font_family="monospace",
                ),
                max_height=360,
                padding=10,
                border=ft.Border(
                    left=ft.BorderSide(1, ft.Colors.RED_100),
                    top=ft.BorderSide(1, ft.Colors.RED_100),
                    right=ft.BorderSide(1, ft.Colors.RED_100),
                    bottom=ft.BorderSide(1, ft.Colors.RED_100),
                ),
                border_radius=4,
                scroll=ft.ScrollMode.AUTO,
            )
            copy_btn = ft.Container(
                content=ft.Text("复制报错内容", color=ft.Colors.WHITE, size=13),
                bgcolor=ft.Colors.BLUE,
                padding=ft.Padding(12, 6, 12, 6),
                border_radius=4,
                ink=True,
                on_click=lambda e: page.clipboard.set(full_err),
            )
            show_modal(
                page,
                title="页面出错",
                width=620,
                body=[
                    ft.Text("鼠标拖选下方文字即可复制，或点「复制报错内容」按钮",
                            size=12, color=ft.Colors.RED_700),
                    copy_btn,
                    err_box,
                ],
                actions=[("知道了", None)],
            )

    # === 侧边栏 ===
    # 暴露给聊天组件：从「对话设置 → 选择知识库」跳到知识库页选择模式
    page.switch_page = switch_page
    sidebar = Sidebar(page, on_page_change=switch_page, on_open_conversation=open_chat)

    # === 主布局（侧边栏 + 内容区）===
    main_layout = ft.Row(
        [
            sidebar.container,
            ft.VerticalDivider(width=0, color="transparent"),
            content_area,
        ],
        expand=True,
        spacing=0,
    )

    # === 启动动画层 ===
    splash_overlay, splash_start = build_splash(page)

    # === 用 Stack 叠放：主布局在下，动画层在上 ===
    page.add(
        ft.Stack(
            [main_layout, splash_overlay],
            expand=True,
        )
    )

    # === 初始加载首页 ===
    content_area.content = build_home_view()
    page.update()

    # === 播放启动动画 ===
    def _on_splash_done():
        """动画结束后移除动画层"""
        # 把 Stack 里的内容替换成纯主布局
        page.controls.clear()
        page.add(main_layout)
        page.update()

    page.run_task(splash_start, _on_splash_done)


# === 启动入口 ===
if __name__ == "__main__":
    ft.run(main, view=ft.AppView.FLET_APP)
