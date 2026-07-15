"""无敌 AI — 绝对定位栅格通用引擎

被「任务」页（views/history.py）与「技能」页（views/skills_manager.py）复用，
避免两套平行实现、功能对不齐。

本模块只含【与数据无关】的几何 / 拖拽 / 尺寸弹窗逻辑：
- compute_dims：根据可用宽度算出列宽，使 N 列 + 间距恰好铺满、横向严丝合缝
- draw_grid_lines：底层坐标纸式网格线（竖线 + 横线，最右/最下钳进 Stack 内防被裁）
- make_drop_cell：编辑模式下一个可投放的 1×1 格子（DragTarget）；落下时回调 on_accept(c, r, name)
- show_resize_modal：「调整卡片尺寸」弹窗（列数 × 行数）；保存时回调 on_save(nw, nh)
- make_icon：卡片右上角操作图标按钮（emoji 文本 + 点击 + 悬浮提示）

各页自己负责：从数据源（数据库 / 技能注册表）读取卡片、持久化位置与尺寸、
以及卡片内的具体内容（对话名 / 技能名等）。
"""

import flet as ft
import theme
from components.modal import show_modal, show_snack as _modal_show_snack

# ===== 栅格尺寸常量（行高/间距固定；列宽为动态）=====
NUM_COLS = 8          # 栅格总列数（卡片列坐标 0..7，尺寸列数 1..8）
ROW_H = 100           # 单格高（固定）
GAP = 10              # 卡片/格子间距
GRID_LINE = "#E6E9ED"  # 网格线颜色（浅灰蓝）
CELL_HL = "#3391A7F0"  # 拖拽悬停时格子高亮色（半透明主题蓝）
DEFAULT_COL_W = 120   # 内容区宽度未知时的回退列宽


def compute_dims(avail_w, num_cols=NUM_COLS, gap=GAP, row_h=ROW_H):
    """返回 (col_w, cell_w, cell_h, content_w)。

    列宽用浮点精确等分，使 num_cols 列 + (num_cols-1) 个间距恰好铺满 avail_w，
    横向严丝合缝不丢像素。avail_w 太小时回退到默认估算。
    """
    if avail_w is None or avail_w < 200:
        avail_w = 900
    col_w = (avail_w - (num_cols - 1) * gap) / num_cols
    if col_w < 80:
        col_w = 80
    cell_w = col_w + gap
    cell_h = row_h + gap
    content_w = num_cols * col_w + (num_cols - 1) * gap  # = avail_w（未触发 <80 兜底时）
    return col_w, cell_w, cell_h, content_w


def draw_grid_lines(grid_stack, grid_rows, cell_w, cell_h, content_w, content_h,
                    num_cols=NUM_COLS, grid_line=GRID_LINE):
    """在 grid_stack 里画底层坐标纸式网格线。

    最右竖线 / 最下横线原本落在 x=content_w / top=content_h（Stack 边界上），
    Flet 的 Stack 默认裁剪溢出内容，这条 1px 边框会被切掉 → 右侧/底部「没封口」。
    故把越界的线钳制到 content_w-1 / content_h-1，让整条线落在 Stack 内部始终可见。
    """
    for i in range(num_cols + 1):
        x = i * cell_w
        if x > content_w - 1:
            x = content_w - 1
        grid_stack.controls.append(
            ft.Container(left=x, top=0, width=1, height=content_h, bgcolor=grid_line))
    for j in range(grid_rows + 1):
        top = j * cell_h
        if top > content_h - 1:
            top = content_h - 1
        grid_stack.controls.append(
            ft.Container(left=0, top=top, width=content_w, height=1, bgcolor=grid_line))


def make_drop_cell(page, c, r, cell_w, cell_h, group, hl_color=CELL_HL, on_accept=None):
    """返回一个 1×1 的可投放格子（DragTarget），用于编辑模式下承接拖拽落点。

    on_accept(c, r, name) 在卡片被放下到该格时回调；name 来自被拖 Draggable 的 data。
    悬停高亮、离开复原都在本函数内处理，调用方无需关心。
    """
    hl = ft.Container(width=cell_w, height=cell_h, border_radius=8)

    def on_will(e):
        hl.bgcolor = hl_color
        hl.update()

    def on_leave(e):
        hl.bgcolor = None
        hl.update()

    def on_acc(e):
        src = page.get_control(e.src_id)
        name = getattr(src, "data", None)
        if not name:
            return
        if on_accept is not None:
            on_accept(c, r, name)

    dt = ft.DragTarget(
        group=group, content=hl,
        on_accept=on_acc, on_will_accept=on_will, on_leave=on_leave,
    )
    return ft.Container(left=c * cell_w, top=r * cell_h, content=dt)


def show_resize_modal(page, title, cw, ch, num_cols=NUM_COLS, on_save=None):
    """弹出「调整卡片尺寸」弹窗：列数(1..num_cols) × 行数(≥1)。

    校验不通过时返回 False（不关闭弹窗）；通过则调用 on_save(nw, nh)。
    """
    col_field = ft.TextField(value=str(cw), label=f"列数 (1-{num_cols})", width=110)
    row_field = ft.TextField(value=str(ch), label="行数", width=110)

    def do_resize(e):
        try:
            nw = int(col_field.value.strip())
            nh = int(row_field.value.strip())
        except (ValueError, AttributeError):
            _modal_show_snack(page, "请输入有效数字", ft.Colors.ORANGE_600)
            return False
        if nw < 1 or nh < 1 or nw > num_cols:
            _modal_show_snack(page, f"列数需 1-{num_cols}，行数≥1", ft.Colors.ORANGE_600)
            return False
        if on_save is not None:
            on_save(nw, nh)

    show_modal(
        page, title=title,
        body=[ft.Row([col_field, ft.Text("×", size=16, color=theme.TEXT_SECONDARY), row_field],
                     spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)],
        actions=[("取消", None), ("保存", do_resize, ft.ButtonStyle(color=ft.Colors.GREEN_400))],
        width=320,
    )


def make_icon(emoji, handler, tooltip_text, size=13, icon_w=20, danger=False,
              color=None, narrow=False):
    """卡片右上角操作图标按钮（emoji 文本 + 点击 + 悬浮提示）。

    窄卡片自动缩小图标，保证「删除 / 调整尺寸」等按钮永远在卡片内、不被裁掉。
    """
    iw = 14 if narrow else icon_w
    isz = 11 if narrow else size
    return ft.Container(
        content=ft.Text(emoji, size=isz,
                        color=ft.Colors.RED_400 if danger else (color or theme.TEXT_SECONDARY)),
        width=iw, height=iw,
        alignment=ft.Alignment(0, 0),
        border_radius=5, ink=True,
        tooltip=tooltip_text,
        on_click=handler,
    )
