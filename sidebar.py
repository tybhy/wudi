"""无敌 AI — 侧边栏组件

自定义侧边栏，不依赖 Flet 的 NavigationRail。
支持展开/折叠、选中高亮、导航项切换。

注意：本文件兼容 Flet 0.85+（该版本移除了 UserControl），
改用普通类 + 手动重建容器。
"""

import flet as ft
import theme
import database
import utils.time as time


class SidebarItem:
    """一个导航项的数据结构：图标（emoji）、标签文字、页面 key"""

    def __init__(self, icon: str, label: str, page_key: str):
        self.icon = icon
        self.label = label
        self.page_key = page_key


# 导航项定义（主菜单）；记忆 / 设置 放在历史对话上面
NAV_ITEMS = [
    SidebarItem("🏠", "首页", "home"),
    SidebarItem("➕", "新建对话", "new_chat"),
    SidebarItem("🤖", "助手", "assistant"),
    SidebarItem("🧠", "记忆", "memory"),
    SidebarItem("📚", "知识库", "knowledge"),
    SidebarItem("⚡", "技能", "skills"),
    SidebarItem("🔗", "工作流", "workflow"),
    SidebarItem("⚙", "设置", "settings"),
    SidebarItem("🕐", "任务", "history"),
]

# 底部分隔线下面的项目
BOTTOM_ITEMS = [
    SidebarItem("📋", "关于", "about"),
]


def _fmt_history_time(s):
    """把数据库存的时间字符串（ISO）格式化为「7月14日 12:21」（复用 utils.time）"""
    return time.format_cn(s)


class Sidebar:
    """
    自定义侧边栏。

    用法：
        sidebar = Sidebar(page, on_page_change=lambda key: print(f"切换到 {key}"))
        # 设置当前选中项
        sidebar.selected_key = "home"
        # 获取容器
        content = sidebar.container
    """

    def __init__(self, page: ft.Page, on_page_change=None, on_open_conversation=None):
        self.page = page
        self.on_page_change = on_page_change
        self.on_open_conversation = on_open_conversation
        self._selected_key = "home"
        self._expanded = True
        self._history_expanded = False  # 历史会话列表默认收起（点小箭头才展开）
        self._active_conv_id = None  # 当前打开的对话 id，用于高亮

        # 创建外层容器（宽度会随折叠/展开变化）
        self.container = ft.Container(
            bgcolor=theme.BG_SIDEBAR,
            border=ft.Border(right=ft.BorderSide(1, theme.DIVIDER_COLOR), top=None, bottom=None, left=None),
            animate=ft.Animation(200, ft.AnimationCurve.EASE_IN_OUT),
            padding=ft.Padding(right=None, left=None, top=16, bottom=8),
        )
        # 填充内容
        self._rebuild()

    @property
    def selected_key(self):
        return self._selected_key

    @selected_key.setter
    def selected_key(self, value):
        self._selected_key = value
        self._rebuild()

    def _on_item_click(self, page_key):
        """导航项被点击"""
        self._selected_key = page_key
        if self.on_page_change:
            self.on_page_change(page_key)
        self._rebuild()

    def _on_toggle(self, e):
        """折叠/展开按钮被点击"""
        self._expanded = not self._expanded
        self._rebuild()

    def _build_nav_item(self, item: SidebarItem) -> ft.Container:
        """根据展开/折叠状态构建一个导航项"""
        is_selected = self._selected_key == item.page_key

        # 折叠态：只显示图标
        if not self._expanded:
            c = ft.Container(
                content=ft.Text(
                    item.icon,
                    size=22,
                    text_align=ft.TextAlign.CENTER,
                ),
                width=theme.SIDEBAR_COLLAPSED_WIDTH,
                height=44,
                alignment=ft.Alignment(0, 0),
                border_radius=8,
                bgcolor=theme.BG_SIDEBAR_SELECTED if is_selected else None,
                tooltip=item.label,
            )
            c.on_click = lambda e, k=item.page_key: self._on_item_click(k)
            return c

        # 展开态：左边竖条 + 图标 + 文字
        c = ft.Container(
            content=ft.Row(
                [
                    ft.Container(
                        width=3,
                        height=28,
                        border_radius=2,
                        bgcolor=theme.MAIN_COLOR if is_selected else None,
                    ),
                    ft.Text(item.icon, size=18),
                    ft.Text(
                        item.label,
                        size=14,
                        color=theme.MAIN_COLOR if is_selected else theme.TEXT_PRIMARY,
                        weight=ft.FontWeight.W_500 if is_selected else ft.FontWeight.NORMAL,
                    ),
                ],
                spacing=10,
            ),
            padding=ft.Padding(bottom=None, top=None, left=16, right=16),
            height=40,
            border_radius=8,
            bgcolor=theme.BG_SIDEBAR_SELECTED if is_selected else None,
        )
        c.on_click = lambda e, k=item.page_key: self._on_item_click(k)
        return c

    # ================================================================
    # 历史对话 → 可折叠的「历史会话」列表（仿 WorkBuddy「任务」面板）
    # ================================================================

    def _toggle_history(self, e=None):
        """折叠 / 展开历史会话列表"""
        self._history_expanded = not self._history_expanded
        self._rebuild()

    def _build_history_nav_item(self):
        """历史对话导航项（展开态）：左侧主按钮（点 → 网格页），
        右侧小按钮（点 → 展开/收起历史会话列表）。两者并列、互不冒泡。"""
        is_selected = self._selected_key == "history"
        caret = "▾" if self._history_expanded else "▸"
        # 左侧主按钮：点它进历史网格页
        left = ft.Container(
            content=ft.Row([
                ft.Container(width=3, height=28, border_radius=2,
                             bgcolor=theme.MAIN_COLOR if is_selected else None),
                ft.Text("🕐", size=18),
                ft.Text("任务", size=14,
                        color=theme.MAIN_COLOR if is_selected else theme.TEXT_PRIMARY,
                        weight=ft.FontWeight.W_500 if is_selected else ft.FontWeight.NORMAL),
            ], spacing=10),
            expand=True, height=40, border_radius=8,
            bgcolor=theme.BG_SIDEBAR_SELECTED if is_selected else None,
            padding=ft.Padding(left=16, right=8, top=None, bottom=None),
            on_click=lambda e: self._on_item_click("history"),
            tooltip="打开任务网格",
        )
        # 右侧小按钮：点它展开/收起历史会话列表（不触发进网格）
        small = ft.Container(
            content=ft.Text(caret, size=12, color=theme.TEXT_SECONDARY),
            width=32, height=40, alignment=ft.Alignment(0, 0), border_radius=8,
            bgcolor=theme.BG_SIDEBAR_SELECTED if (is_selected and self._history_expanded) else None,
            on_click=lambda e: self._toggle_history(),
            tooltip="展开/收起历史会话列表",
            ink=True,
        )
        return ft.Container(content=ft.Row([left, small], spacing=2), height=40)

    def _load_history_summaries(self):
        """从数据库取最近若干对话的简介（名称 + 首句消息 / 人设）"""
        try:
            with database.get_db_context() as conn:
                rows = conn.execute(
                    "SELECT id, name, system_prompt, updated_at "
                    "FROM conversations ORDER BY updated_at DESC"
                ).fetchall()
            result = []
            for r in rows:
                cid, name, prompt, updated_at = r
                # 优先用第一句用户消息做简介，否则用系统提示词，都没有则占位
                preview = ""
                with database.get_db_context() as conn2:
                    m = conn2.execute(
                        "SELECT content FROM messages WHERE conversation_id=? AND role='user' "
                        "ORDER BY created_at ASC LIMIT 1",
                        (cid,),
                    ).fetchone()
                if m and m[0]:
                    preview = m[0]
                elif prompt:
                    preview = prompt
                else:
                    preview = "（暂无消息）"
                preview = preview.replace("\n", " ").strip()[:24]
                result.append((cid, name or "新对话", preview, updated_at))
            return result
        except Exception:
            return []

    def _build_history_list(self):
        """渲染历史会话列表（每行：名称 + 简介，点击直接打开）"""
        items = self._load_history_summaries()
        if not items:
            return ft.Container(
                content=ft.Text("还没有对话", size=12, color=theme.TEXT_SECONDARY, italic=True),
                padding=ft.Padding(left=36, top=2, right=12, bottom=4),
                expand=True,
            )
        active = getattr(self, "_active_conv_id", None)
        rows = []
        for cid, name, preview, updated_at in items:
            is_active = (cid == active)
            row = ft.Container(
                content=ft.Column([
                    ft.Text(
                        name, size=13,
                        weight=ft.FontWeight.W_500 if is_active else ft.FontWeight.NORMAL,
                        color=theme.MAIN_COLOR if is_active else theme.TEXT_PRIMARY,
                        overflow=ft.TextOverflow.ELLIPSIS, max_lines=1,
                    ),
                    ft.Text(
                        preview, size=11, color=theme.TEXT_SECONDARY,
                        overflow=ft.TextOverflow.ELLIPSIS, max_lines=1,
                    ),
                    ft.Text(
                        _fmt_history_time(updated_at), size=10,
                        color=theme.TEXT_SECONDARY,
                    ),
                ], spacing=1),
                padding=ft.Padding(left=36, top=5, right=12, bottom=5),
                border_radius=6,
                bgcolor=theme.BG_SIDEBAR_SELECTED if is_active else None,
                on_click=lambda e, c=cid: self._on_open_conversation(c),
                ink=True,
            )
            rows.append(row)
        # 自带独立小滚动框（只滚对话历史本身，不带动整个导航栏），
        # expand 占满「任务」项到「关于」上方的剩余空间，延伸到最下面。
        return ft.Container(
            content=ft.ListView(controls=rows, spacing=2, scroll=ft.ScrollMode.AUTO, expand=True),
            expand=True,
            padding=ft.Padding(left=0, top=2, right=0, bottom=4),
        )

    def _on_open_conversation(self, conv_id):
        """点击历史会话项：高亮 + 打开该对话"""
        self._active_conv_id = conv_id
        self._selected_key = "history"
        if self.on_open_conversation:
            self.on_open_conversation(conv_id)
        self._rebuild()

    def _rebuild(self):
        """重建侧边栏内部所有导航项（状态变化时调用）"""
        width = theme.SIDEBAR_WIDTH if self._expanded else theme.SIDEBAR_COLLAPSED_WIDTH

        # 导航项（展开态的历史对话项含内嵌小按钮 + 历史会话列表）
        # 注意：整个导航栏（首页/助手/设置/关于等）不做整体滚动，
        # 只有「任务」展开后的历史列表自带独立小滚动框（见 _build_history_list）。
        nav_items = []
        for item in NAV_ITEMS:
            if self._expanded and item.page_key == "history":
                nav_items.append(self._build_history_nav_item())
                if self._history_expanded:
                    nav_items.append(self._build_history_list())
            else:
                nav_items.append(self._build_nav_item(item))
        bottom_items = [self._build_nav_item(item) for item in BOTTOM_ITEMS]

        # 折叠/展开侧边栏按钮（固定最底）
        toggle_icon = "◀" if self._expanded else "▶"
        toggle_btn = ft.Container(
            content=ft.Text(toggle_icon, size=16, color=theme.TEXT_SECONDARY),
            alignment=ft.Alignment(0, 0),
            height=36,
        )
        toggle_btn.on_click = self._on_toggle

        # 占位：仅当「任务」历史列表未以 expand 占满剩余空间时（折叠态 / 历史收起），
        # 才插入 expand 占位把关于 + 折叠按钮顶到最底；
        # 历史列表已 expand 占满时（任务展开）则不插，避免两个 expand 在 Column 里平分空间。
        column_children = list(nav_items)
        if not (self._expanded and self._history_expanded):
            column_children.append(ft.Container(expand=True))
        column_children.append(
            ft.Container(
                height=1,
                bgcolor=theme.DIVIDER_COLOR,
                margin=ft.Margin(left=16, top=0, right=16, bottom=0),
                visible=self._expanded,
            )
        )
        column_children.extend(bottom_items)  # 关于（固定放在最底下）
        column_children.append(toggle_btn)
        self.container.content = ft.Column(
            column_children,
            spacing=4,
            expand=True,
        )
        self.container.width = width

        # 通知 Flet 刷新界面
        if self.page:
            self.page.update()
