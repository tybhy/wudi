"""无敌 AI — 记忆查看 / 管理页面

列出「关于用户的记忆摘要」(assistant_memory 表)：既有助手在长对话后自动生成的，
也有用户在这里手动新增的。支持：搜索过滤、查看全文、编辑、删除、手动新增。
让原本只在后台静默写入的「记忆闭环」变得可见、可管理。

Flet 0.85.3 注意点：
- 弹窗统一用 components.modal.show_modal（规避 AlertDialog 关不掉 / 交叉轴对齐失效）
- SnackBar 必须两步 update（先 append 挂载，再 open=True）才会立即弹出
"""

import flet as ft
import theme
import database
from components.modal import show_modal, show_snack as _modal_show_snack
import utils.time as time


def build_memory_view(page: ft.Page):
    """构建记忆管理页面"""

    keyword = [""]

    count_text = ft.Text("", size=13, color=theme.TEXT_SECONDARY)
    list_col = ft.Column(
        [], scroll=ft.ScrollMode.AUTO, expand=True,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH, spacing=10,
    )

    def show_snack(text, color=None):
        # 复用公共 SnackBar 实现（两步 update 规避 Flet 0.85.3 不弹出）
        _modal_show_snack(page, text, color)

    # ===== 单条记忆卡片 =====
    def build_card(mid, summary, created_at):
        display_time = time.format_iso(created_at)

        edit_btn = ft.Container(
            content=ft.Text("✏️", size=14), width=28, height=28,
            alignment=ft.Alignment(0, 0), border_radius=6, ink=True,
            tooltip="编辑", on_click=lambda e, m=mid, s=summary: show_edit_modal(m, s),
        )
        del_btn = ft.Container(
            content=ft.Text("🗑️", size=14), width=28, height=28,
            alignment=ft.Alignment(0, 0), border_radius=6, ink=True,
            tooltip="删除", on_click=lambda e, m=mid: confirm_delete(m),
        )

        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Text("🧠", size=15),
                    ft.Text(display_time, size=11, color=theme.TEXT_SECONDARY),
                    ft.Container(expand=True),
                    edit_btn, del_btn,
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                         vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Container(height=8),
                ft.Text(summary, size=13, color=theme.TEXT_PRIMARY),
            ], spacing=0),
            padding=14, bgcolor=theme.BG_CARD,
            border=ft.Border.all(1, theme.DIVIDER_COLOR),
            border_radius=theme.CARD_RADIUS,
        )

    # ===== 删除确认 =====
    def confirm_delete(mid):
        def do_delete(e):
            database.delete_memory(mid)
            load_memories()
            show_snack("记忆已删除", ft.Colors.GREEN_400)
        show_modal(
            page, title="确认删除这条记忆？",
            body=ft.Text("删除后助手将不再「记得」这条信息。", size=13, color=theme.TEXT_SECONDARY),
            actions=[("取消", None), ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400))],
        )

    # ===== 编辑弹窗 =====
    def show_edit_modal(mid, current):
        field = ft.TextField(value=current, label="记忆内容", multiline=True,
                             min_lines=3, max_lines=8, width=420,
                             border_color=theme.MAIN_COLOR)

        def do_save(e):
            if not field.value or not field.value.strip():
                show_snack("内容不能为空", ft.Colors.ORANGE_600)
                return False
            database.update_memory(mid, field.value)
            load_memories()
            show_snack("记忆已更新", ft.Colors.GREEN_400)
        show_modal(
            page, title="编辑记忆", body=[field],
            actions=[("取消", None), ("保存", do_save, ft.ButtonStyle(color=ft.Colors.GREEN_400))],
            width=460,
        )

    # ===== 新增弹窗 =====
    def show_add_modal(e=None):
        field = ft.TextField(label="新增一条记忆", multiline=True,
                             min_lines=3, max_lines=8, width=420,
                             border_color=theme.MAIN_COLOR,
                             hint_text="例如：用户喜欢用中文交流，正在做一个 Flet 桌面项目")

        def do_add(e):
            if not field.value or not field.value.strip():
                show_snack("内容不能为空", ft.Colors.ORANGE_600)
                return False
            database.add_memory(field.value)
            load_memories()
            show_snack("已新增记忆", ft.Colors.GREEN_400)
        show_modal(
            page, title="新增记忆", body=[field],
            actions=[("取消", None), ("添加", do_add, ft.ButtonStyle(color=ft.Colors.GREEN_400))],
            width=460,
        )

    # ===== 加载列表（含搜索过滤）=====
    def load_memories():
        rows = database.get_all_memories()
        kw = keyword[0].strip().lower()
        if kw:
            rows = [r for r in rows if kw in (r[1] or "").lower()]
        list_col.controls.clear()
        if not rows:
            tip = "还没有任何记忆。" if not keyword[0].strip() else "没有匹配的记忆。"
            list_col.controls.append(ft.Container(
                content=ft.Column([
                    ft.Text("🧠", size=40, color=theme.DIVIDER_COLOR,
                            text_align=ft.TextAlign.CENTER),
                    ft.Container(height=8),
                    ft.Text(tip, size=14, color=theme.TEXT_SECONDARY,
                            text_align=ft.TextAlign.CENTER),
                    ft.Container(height=4),
                    ft.Text("和助手多聊几句，或点右上角「➕ 新增记忆」",
                            size=12, color=theme.TEXT_SECONDARY,
                            text_align=ft.TextAlign.CENTER),
                ], horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                alignment=ft.Alignment(0, 0), expand=True,
                padding=ft.Padding(top=60, left=0, right=0, bottom=0),
            ))
        else:
            for (mid, summary, created_at) in rows:
                list_col.controls.append(build_card(mid, summary, created_at))
        count_text.value = f"共 {len(rows)} 条记忆" + (
            f"（筛选「{keyword[0].strip()}」）" if kw else "")
        page.update()

    def on_search(e):
        keyword[0] = e.control.value or ""
        load_memories()

    search_box = ft.TextField(
        hint_text="🔍 搜索记忆内容…", width=240, height=40,
        on_change=on_search, border_radius=20,
        content_padding=ft.Padding(12, 0, 12, 0),
    )
    add_btn = ft.Container(
        content=ft.Text("➕ 新增记忆", size=13, color=ft.Colors.WHITE),
        padding=ft.Padding(16, 8, 16, 8), border_radius=18,
        bgcolor=theme.MAIN_COLOR, ink=True, on_click=show_add_modal,
    )

    load_memories()

    return ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Text("🧠 记忆", size=24, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY),
                ft.Container(expand=True),
                add_btn,
                search_box,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                     vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=6),
            count_text,
            ft.Container(height=10),
            ft.Container(expand=True, content=list_col),
        ], expand=True, spacing=0),
        expand=True, bgcolor=theme.BG_WHITE, padding=ft.Padding(40, 40, 40, 40),
    )
