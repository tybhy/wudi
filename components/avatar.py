"""无敌 AI — 共用的头像选择网格

把 chat.py 的 build_avatars 与 settings.py 的 build_avatar_selector 合并成一份，
通过参数区分尺寸 / 是否显示文件名。点击头像时回调 on_select(afile)。

差异保留：
- settings 用 size=48、show_name=True、border_radius=12
- chat    用 size=40、show_name=False、border_radius=10
"""

from __future__ import annotations

import os
import shutil

import flet as ft
import theme
from utils.tk_dialogs import tk_select_file as _tk_select_file


def build_avatar_grid(avatar_row, agent_avatars, selected_avatar, on_select, *,
                       size: int = 40, show_name: bool = False,
                       border_radius: int = 10):
    """在 avatar_row 容器里渲染头像选择网格。

    参数:
        avatar_row:      要填充的 ft.Row 容器
        agent_avatars:   头像文件名列表，如 ["assistant.png", "default.png"]
        selected_avatar: 长度为 1 的列表，存当前选中的文件名 [selected]
        on_select:       点击某头像时的回调 on_select(afile)
        size:            头像直径（像素）
        show_name:       是否在头像下方显示文件名
        border_radius:   选中边框外框圆角
    """
    avatar_row.controls.clear()
    radius = size / 2
    for afile in agent_avatars:
        apath = os.path.join("resources", "agents", afile)
        is_sel = afile == selected_avatar[0]
        has_file = os.path.exists(apath)

        inner = [
            ft.Image(src=apath, width=size, height=size, fit=ft.BoxFit.COVER,
                     border_radius=ft.BorderRadius(radius, radius, radius, radius))
            if has_file else
            ft.Container(width=size, height=size,
                         border_radius=ft.BorderRadius(radius, radius, radius, radius),
                         bgcolor=theme.MAIN_COLOR, alignment=ft.Alignment(0, 0),
                         content=ft.Text(afile[:1].upper(), size=max(12, size // 3),
                                         color=ft.Colors.WHITE)),
        ]
        if show_name:
            inner.append(ft.Text(afile, size=10, color=theme.TEXT_SECONDARY))

        c = ft.Container(
            content=ft.Column(inner, spacing=4 if show_name else 2,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            border=ft.Border(
                top=ft.BorderSide(2, theme.MAIN_COLOR if is_sel else "transparent"),
                left=ft.BorderSide(2, theme.MAIN_COLOR if is_sel else "transparent"),
                right=ft.BorderSide(2, theme.MAIN_COLOR if is_sel else "transparent"),
                bottom=ft.BorderSide(2, theme.MAIN_COLOR if is_sel else "transparent"),
            ),
            border_radius=border_radius, padding=6,
        )
        c.on_click = lambda e, a=afile: on_select(a)
        avatar_row.controls.append(c)


def pick_and_upload_avatar(title="选择头像图片"):
    """弹文件框选图片，复制到 resources/agents/，返回新文件名；未选返回 None。

    聊天页与设置页的「上传头像」逻辑完全相同，统一在此实现，
    调用方拿到文件名后再决定存到哪（设置项 / 对话列）。
    """
    path = _tk_select_file(
        [("图片文件", "*.png"), ("图片文件", "*.jpg"), ("图片文件", "*.jpeg")],
        title=title,
    )
    if not path:
        return None
    filename = os.path.basename(path)
    dst = os.path.join("resources", "agents", filename)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(path, dst)
    return filename
