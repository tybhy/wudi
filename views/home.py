"""无敌 AI — 首页"""

import flet as ft
import theme
import os


def build_home_view():
    """构建首页：'无敌'两个大字 + 副标题"""

    # 尝试加载 Logo
    logo_path = os.path.join("resources", "app", "app_logo.png")
    logo = None
    if os.path.exists(logo_path):
        logo = ft.Image(
            src=logo_path,
            width=200,
            height=80,
            fit=ft.BoxFit.CONTAIN,
        )

    # 尝试加载背景图
    bg_path = os.path.join("resources", "backgrounds", "home_bg.png")
    bg_image = None
    if os.path.exists(bg_path):
        bg_image = bg_path

    # 构建内容
    children = []
    if logo:
        children.append(logo)
        children.append(ft.Container(height=24))  # 间距

    children.extend([
        ft.Text(
            "无  敌",
            size=72,
            color=theme.MAIN_COLOR,
            weight=ft.FontWeight.BOLD,
            text_align=ft.TextAlign.CENTER,
        ),
        ft.Container(height=8),
        ft.Text(
            "你的 AI 助手",
            size=16,
            color=theme.TEXT_SECONDARY,
            text_align=ft.TextAlign.CENTER,
        ),
    ])

    content = ft.Container(
        content=ft.Column(
            children,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        alignment=ft.Alignment(0, 0),
        expand=True,
        image=ft.DecorationImage(src=bg_image, fit=ft.BoxFit.COVER) if bg_image else None,
        bgcolor=theme.BG_WHITE if not bg_image else None,
    )

    return content
