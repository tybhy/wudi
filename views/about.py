"""无敌 AI — 关于页面"""

import flet as ft
import theme


def build_about_view():
    """构建关于页面"""

    return ft.Container(
        content=ft.Column(
            [
                ft.Container(height=60),
                ft.Text(
                    "无  敌",
                    size=36,
                    color=theme.MAIN_COLOR,
                    weight=ft.FontWeight.BOLD,
                    text_align=ft.TextAlign.CENTER,
                ),
                ft.Text(
                    "无敌 AI",
                    size=16,
                    color=theme.TEXT_SECONDARY,
                    text_align=ft.TextAlign.CENTER,
                ),
                ft.Container(height=32),
                ft.Text("版本：v1.0.0", size=14, color=theme.TEXT_PRIMARY),
                ft.Text("作者：太阳薄荷雨", size=14, color=theme.TEXT_PRIMARY),
                ft.Text("技术：Python + Flet + SQLite", size=14, color=theme.TEXT_SECONDARY),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        alignment=ft.Alignment(0, 0),
        expand=True,
        bgcolor=theme.BG_WHITE,
    )
