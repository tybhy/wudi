"""无敌 AI — 启动动画

首次打开软件时播放：Logo 从中间由小变大，停留片刻后淡出消失。
"""

import flet as ft
import os
import asyncio


def build_splash(page: ft.Page):
    """
    创建启动动画层，覆盖在页面上方。

    返回：
        overlay:  覆盖层控件
        start_fn: 启动动画的 async 回调（调用方用 page.run_task(start_fn(on_finish)) 启动）
    """

    overlay = [None]

    # ================================================================
    # 查找 logo 图片
    # ================================================================
    logo_src = None
    for name in ["app_icon.png", "favicon.png", "app_logo.png"]:
        p = os.path.join("resources", "app", name)
        if os.path.exists(p):
            logo_src = p
            break

    # ================================================================
    # 构建动画控件（写到闭包里，避免和已有页面冲突）
    # ================================================================

    bg = ft.Container(
        expand=True,
        bgcolor="#AAD7D9",
        alignment=ft.Alignment(0, 0),
    )
    bg.animate_opacity = ft.Animation(500, ft.AnimationCurve.EASE_OUT)

    if logo_src:
        logo = ft.Image(src=logo_src, width=160, height=64, fit=ft.BoxFit.CONTAIN)
    else:
        logo = ft.Text("无  敌", size=48, color=ft.Colors.WHITE,
                        weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.CENTER)

    logo_cont = ft.Container(content=logo, alignment=ft.Alignment(0, 0))
    logo_cont.animate_scale = ft.Animation(700, ft.AnimationCurve.DECELERATE)
    logo_cont.animate_opacity = ft.Animation(400, ft.AnimationCurve.EASE_OUT)
    logo_cont.scale = 0.3
    logo_cont.opacity = 0.9

    sub = ft.Text("你的 AI 助手", size=16, color=ft.Colors.WHITE70, text_align=ft.TextAlign.CENTER)
    sub_cont = ft.Container(content=sub, alignment=ft.Alignment(0, 0),
                            margin=ft.Margin(top=12, left=0, right=0, bottom=0))
    sub_cont.animate_opacity = ft.Animation(400, ft.AnimationCurve.EASE_OUT)
    sub_cont.opacity = 0.6

    splash_col = ft.Column(
        [logo_cont, sub_cont],
        alignment=ft.MainAxisAlignment.CENTER,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
    )

    overlay_ctrl = ft.Stack([bg, splash_col], expand=True)

    async def start(on_finish):
        """动画序列（主线程执行，不卡 UI）"""
        # 1. Logo 放大：0.3 → 1.0
        logo_cont.scale = 1.0
        logo_cont.update()
        await asyncio.sleep(0.3)

        # 2. 副标题完全显现
        sub_cont.opacity = 1.0
        sub_cont.update()
        await asyncio.sleep(0.8)

        # 3. 全体淡出
        bg.opacity = 0.0
        logo_cont.opacity = 0.0
        sub_cont.opacity = 0.0
        bg.update()
        logo_cont.update()
        sub_cont.update()
        await asyncio.sleep(0.5)

        on_finish()

    return overlay_ctrl, start
