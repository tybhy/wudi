"""无敌 AI — 通用弹窗组件

封装「自定义 overlay 模态」写法，规避 Flet 0.85.3 的两个坑：
1. AlertDialog 在 0.85.3 下 open 不可靠、关不掉；
2. Stack / Column 的交叉轴对齐（horizontal_alignment 等）失效，导致卡片不居中、被拉成竖长条。

统一用「外层半透明遮罩 Container（主轴竖直居中）→ 内层 Row（主轴水平居中）→ 卡片」的
结构实现双向居中，所有弹窗（删除确认、重命名、改尺寸、错误提示）共用，消除重复代码。

用法：
    from components.modal import show_modal

    def do_delete(e):
        ... 真正删除逻辑 ...

    show_modal(
        page,
        title="确认删除？",
        body=ft.Text("此操作不可恢复"),
        actions=[
            ("取消", None),                               # 点击只关闭弹窗
            ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400)),  # 先执行回调再关闭
        ],
    )

actions 里每个元素：
- 三元组 (label, on_click, style)：自动创建 TextButton，点击时先执行 on_click，
  若 on_click 返回 False 则阻止关闭（用于「校验失败不关弹窗」）；否则自动关闭。
- 也可直接传一个 ft.Control（如自定义的 TextButton），由调用方自己决定是否关闭。

返回 (modal, close_modal)，close_modal(e=None) 用于手动关闭（如右键菜单项点击后关闭）。
"""

import flet as ft
import theme


def show_modal(page, *, title=None, body=None, actions=None, width=360):
    """显示通用居中模态弹窗。返回 (modal, close_modal)。"""
    body_controls = []

    # 标题
    if title is not None:
        if isinstance(title, str):
            body_controls.append(
                ft.Text(title, size=16, weight=ft.FontWeight.W_500, color=theme.TEXT_PRIMARY))
        else:
            body_controls.append(title)
        body_controls.append(ft.Container(height=8))

    # 主体内容（单个控件或控件列表）
    if body is not None:
        if isinstance(body, list):
            body_controls.extend(body)
        else:
            body_controls.append(body)

    # 底部按钮
    if actions:
        body_controls.append(ft.Container(height=16))
        action_row = []
        for item in actions:
            if isinstance(item, (tuple, list)):
                label = item[0]
                on_click = item[1] if len(item) > 1 else None
                style = item[2] if len(item) > 2 else None

                def _make(on_click):
                    def _handler(e):
                        if on_click:
                            result = on_click(e)
                            if result is False:
                                return  # 校验失败：不关闭弹窗
                        close_modal(e)
                    return _handler

                action_row.append(
                    ft.TextButton(label, on_click=_make(on_click), style=style))
            else:
                action_row.append(item)
        body_controls.append(
            ft.Row(action_row, alignment=ft.MainAxisAlignment.END, spacing=8))

    card = ft.Container(
        content=ft.Column(body_controls, spacing=0),
        padding=20, border_radius=12, bgcolor=theme.BG_WHITE, width=width,
        shadow=ft.BoxShadow(blur_radius=12, color="#30000000"),
    )

    def close_modal(e=None):
        if modal in page.overlay:
            page.overlay.remove(modal)
        page.update()

    # 外层遮罩 + 内层居中结构（规避 0.85.3 交叉轴对齐失效）
    modal = ft.Container(
        expand=True, bgcolor="rgba(0,0,0,0.45)", on_click=close_modal,
        content=ft.Column(
            [ft.Row([card], alignment=ft.MainAxisAlignment.CENTER)],
            expand=True, alignment=ft.MainAxisAlignment.CENTER,
        ),
    )
    if modal not in page.overlay:
        page.overlay.append(modal)
    page.update()
    return modal, close_modal


def show_snack(page, text, color=None, duration=2000):
    """显示底部提示条（SnackBar）。

    关键：Flet 0.85.3 下 SnackBar 必须「先 append 挂载、再 open=True」分两次 update
    才会立即弹出；同一次 update 里既 append 又 open 会延迟到下次刷新才蹦出。

    清理：Flet 0.85.3 的 SnackBar 关闭后控件仍残留在 page.overlay，
    若不清理，每次提示都会在 overlay 里累积，长时间使用内存只增不减。
    注意 page.overlay 是只读属性，只能用 .remove() 增删、不能直接赋值。
    """
    # 清理旧的 SnackBar（逐个 remove，不能整体赋值）
    for s in [c for c in page.overlay if isinstance(c, ft.SnackBar)]:
        try:
            page.overlay.remove(s)
        except Exception:
            pass
    snack = ft.SnackBar(content=ft.Text(text), bgcolor=color, duration=duration)
    page.overlay.append(snack)
    page.update()      # 先挂载，让控件在客户端就位
    snack.open = True
    page.update()      # 再打开，触发弹出动画立即显示
