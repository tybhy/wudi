"""无敌 AI — 本地知识库（文件夹）管理页面（网格版 + 编辑布局 + 文件夹详情 + 整体导入）

对齐「技能 / 任务」页的观感：复用 grid_engine 的坐标纸网格、拖拽定位、⤢ 调整尺寸。

概念调整（用户要求）：
- 网格上的每一张卡片 = 一个「文件夹」（即底层 knowledge_bases 行），用来归类、存放某一类资料；
- 点卡片进入【文件夹详情】：看里面的文件清单，可「➕ 添加文件」「📥 导入文件夹到此处」「✕ 删文件」「重命名 / 删除整个文件夹」；
  —— 注意：卡片上【不再】有「添加文件」按钮（用户反馈小卡片自己带这个按钮很奇怪），加文件一律在详情里做。
- 顶部两个入口：
    📁 新建文件夹：建一个空文件夹，之后进详情往里加文件；
    📥 导入文件夹：一键把【整个系统文件夹】里的资料导入，自动建成一个新文件夹。
- 编辑布局（✏️ 编辑布局）：同技能页——卡片可拖拽移动，⤢ 调整尺寸、🗑️ 删除、✏️ 重命名；尺寸/位置持久化到 kb_layout 设置。
- 选择模式（picker）：从某对话「对话设置 → 选择文件夹」跳进来，卡片显示勾选框、点卡片即勾选，
  底部「✅ 确认」写库并跳回原对话（可多选）。

开启「知识库问答」的开关在聊天窗口的「对话设置」里（见 chat_component）。
本页只负责「建文件夹 / 管文件 / 选文件夹」，问答时由 rag.py 检索 + chat_component 注入。

Flet 0.85.3 注意点（与 skills / history 一致）：
- 弹窗统一用 components.modal.show_modal / show_snack（规避 AlertDialog 关不掉）；
- SnackBar 必须两步 update（先 append 挂载，再 open=True）才立即弹出；
- 文件抽取较重（大 PDF 可能卡顿），放在后台线程跑，UI 用 page.run_task 回主线程刷新；
- 网格尺寸用 grid_engine.compute_dims 浮点等分，横向严丝合缝；
- 窗口缩放重排复用 history 的全局 on_resize 包装器（page._history_build_grid）。
"""

import os
import json
import threading

import flet as ft
import theme
import database
import rag
import grid_engine
from components.modal import show_modal, show_snack as _modal_show_snack
from utils.tk_dialogs import tk_select_file, tk_select_folder
import utils.time as time

# 复用 grid_engine 的栅格常量（与 skills / history 完全一致）
NUM_COLS = grid_engine.NUM_COLS
ROW_H = grid_engine.ROW_H
GAP = grid_engine.GAP
# 文件夹卡片默认占 2 列 × 2 行（网格视图下足够放下名称 + 文件数 + 片段数）
KB_W = 2
KB_H = 2
DRAG_GROUP = "kb_grid"  # Draggable / DragTarget 分组名

# 支持的资料扩展名（导入文件夹时按此过滤）
_SUPPORTED_EXT = {".pdf", ".docx", ".xlsx", ".txt", ".md"}

# 上传文件对话框支持的格式（第一项「所有文件」默认选中，弹窗即显示全部类型）
_FILE_TYPES = [
    ("所有文件", "*.*"),
    ("PDF 文档", "*.pdf"),
    ("Word 文档", "*.docx"),
    ("Excel 表格", "*.xlsx"),
    ("文本文件", "*.txt"),
    ("Markdown", "*.md"),
]


def build_knowledge_view(page: ft.Page, picker_conv_id=None, picker_selected=None):
    """构建知识库（文件夹）管理页面（网格版）。

    picker_conv_id 不为 None → 进入「选择模式」：从某对话跳来勾选文件夹，
    picker_selected 为已勾选的 kb_id 集合（用于回显）。确认后写库并跳回该对话。
    """
    picker_mode = picker_conv_id is not None
    selected = set(picker_selected or [])
    edit_mode = [False]            # 是否处于「编辑布局」模式
    current_folder = [None]        # None=网格视图；否则=当前打开的文件夹 id（详情视图）
    dims = {"col_w": 120, "cell_w": 130, "cell_h": 110}

    # ---- 文件夹卡片尺寸 / 位置持久化（编辑拖拽 / 尺寸调整后存这里：fid -> [col,row,w,h]）----
    def _get_layout():
        try:
            v = json.loads(database.get_setting("kb_layout", "{}"))
            if isinstance(v, dict):
                return v
        except (json.JSONDecodeError, TypeError):
            pass
        return {}

    def _set_layout(d):
        database.set_setting("kb_layout", json.dumps(d))

    def show_snack(text, color=None, duration=2500):
        _modal_show_snack(page, text, color, duration=duration)

    # 最外层视图容器占位：build_grid() 里要读它的渲染宽度（真实内容区宽）。
    view_container = None
    # 编辑模式：文件夹 id → 定位 Container 映射，拖拽后只移动单卡
    drag_cells = {}

    # ===== 计算栅格几何（优先真实内容区，其次窗口估算）=====
    def compute_dims():
        pad_w = 80  # view_container 左右 padding 各 40
        sidebar_w = theme.SIDEBAR_WIDTH
        if view_container is not None:
            try:
                vw = int(view_container.width or 0)
            except Exception:
                vw = 0
            if vw >= 200:
                avail_w = vw - pad_w
            else:
                avail_w = (page.window.width or 1200) - sidebar_w - pad_w
        else:
            avail_w = (page.window.width or 1200) - sidebar_w - pad_w
        if avail_w < 200:
            avail_w = 200
        col_w, cell_w, cell_h, content_w = grid_engine.compute_dims(
            avail_w, NUM_COLS, GAP, ROW_H)
        dims["col_w"] = col_w
        dims["cell_w"] = cell_w
        dims["cell_h"] = cell_h
        return content_w

    # ===== 解析每个文件夹的位置 + 尺寸（已存取的用存的，未存的按默认 2×2 自动排到空位）=====
    def resolve_positions(items):
        """把文件夹映射到互不重叠的栅格位置，返回 (positions, grid_rows)。
        positions: {fid: (col,row,w,h)}。两遍布局避免放大后盖住相邻卡片。
        """
        saved = _get_layout()
        result = {}
        used = []
        pending = []

        def _overlaps(c, r, w, h):
            return any(
                not (c + w <= uc or uc + uw <= c or r + h <= ur or ur + uh <= r)
                for (uc, ur, uw, uh) in used
            )

        # 第一遍：按 saved 放置（合法、不重叠者）
        for fid, _, _ in items:
            p = saved.get(fid)
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                c, r = int(p[0] or 0), int(p[1] or 0)
                w = int(p[2]) if len(p) > 2 and p[2] else KB_W
                h = int(p[3]) if len(p) > 3 and p[3] else KB_H
                if 0 <= c <= NUM_COLS - w and r >= 0 and w >= 1 and h >= 1 \
                        and not _overlaps(c, r, w, h):
                    result[fid] = (c, r, w, h)
                    used.append((c, r, w, h))
                    continue
            pending.append((fid, KB_W, KB_H))
        # 第二遍：自动找不重叠空位
        for fid, w, h in pending:
            placed = False
            bottom = max((ur + uh for _, ur, _, uh in used), default=0)
            for r in range(0, bottom + h + 1):
                for c in range(0, NUM_COLS - w + 1):
                    if not _overlaps(c, r, w, h):
                        result[fid] = (c, r, w, h)
                        used.append((c, r, w, h))
                        placed = True
                        break
                if placed:
                    break
            if not placed:
                r = max((ur + uh for _, ur, _, uh in used), default=0)
                result[fid] = (0, r, w, h)
                used.append((0, r, w, h))
        max_row = max((r + h for _, r, _, h in result.values()), default=0)
        grid_rows = max(6, max_row + (3 if edit_mode[0] else 1))
        return result, grid_rows

    # ===== 单条来源文件行（含删除）=====
    def build_source_row(kb_id, source, chunk_count, total_chars, can_delete=True):
        controls = [
            ft.Text("📄", size=13),
            ft.Text(source, size=12, color=theme.TEXT_PRIMARY, expand=True,
                    overflow=ft.TextOverflow.ELLIPSIS, max_lines=1),
            ft.Text(f"{chunk_count} 段 · {total_chars} 字", size=10,
                    color=theme.TEXT_SECONDARY),
        ]
        if can_delete:
            del_btn = ft.Container(
                content=ft.Text("✕", size=11), width=22, height=22,
                alignment=ft.Alignment(0, 0), border_radius=5, ink=True,
                tooltip="删除该文件",
                on_click=lambda e, s=source: confirm_delete_source(kb_id, s),
            )
            controls.append(del_btn)
        return ft.Container(
            content=ft.Row(controls, spacing=6,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(8, 5, 8, 5),
            bgcolor=theme.BG_SIDEBAR, border_radius=7,
        )

    # ===== 单张文件夹卡片（绝对定位；选择器模式可点击勾选；普通模式点击进详情）=====
    def build_card(fid, name, created_at, pos):
        c, r, w, h = pos
        col_w = dims["col_w"]
        card_w = w * col_w + (w - 1) * GAP
        card_h = h * ROW_H + (h - 1) * GAP
        narrow = card_w < 90

        name_text = ft.Text(
            name, size=13, weight=ft.FontWeight.W_500, color=theme.TEXT_PRIMARY,
            max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, expand=True)
        head_right = []
        if picker_mode:
            is_sel = fid in selected
            check = ft.Container(
                width=22, height=22, border_radius=6,
                border=ft.Border.all(2, theme.MAIN_COLOR),
                bgcolor=theme.MAIN_COLOR if is_sel else ft.Colors.TRANSPARENT,
                content=ft.Text("✓" if is_sel else "", size=13, color=ft.Colors.WHITE,
                             text_align=ft.TextAlign.CENTER),
                alignment=ft.Alignment(0, 0),
            )
            head_right = [check]
        elif edit_mode[0]:
            ren_btn = grid_engine.make_icon(
                "✏️", lambda e, f=fid: show_rename_modal(f), "重命名", narrow=narrow)
            del_btn = grid_engine.make_icon(
                "🗑️", lambda e, f=fid: confirm_delete_kb(f, name),
                "删除整个文件夹", danger=True, narrow=narrow)
            res_btn = grid_engine.make_icon(
                "⤢", lambda e, f=fid, cw=w, ch=h: show_resize_modal(f, cw, ch),
                "调整卡片尺寸", narrow=narrow)
            head_right = [ren_btn, del_btn, res_btn]

        header = ft.Row(
            [ft.Text("📁", size=15, color=theme.TEXT_SECONDARY), name_text] + head_right,
            spacing=6, vertical_alignment=ft.CrossAxisAlignment.START)

        fcount = len(database.list_kb_sources(fid))
        total = database.get_kb_chunk_count(fid)
        meta = ft.Row([
            ft.Text(f"{fcount} 个文件", size=11, color=theme.TEXT_SECONDARY),
            ft.Text(f"共 {total} 片段", size=11, color=theme.TEXT_SECONDARY),
        ], spacing=8)

        content = ft.Container(
            content=ft.Column([header, ft.Container(height=6), meta], spacing=0),
            width=card_w, height=card_h, padding=12,
            bgcolor=theme.BG_CARD,
            border=ft.Border.all(1, theme.MAIN_COLOR if (picker_mode and fid in selected)
                                 else theme.DIVIDER_COLOR),
            border_radius=theme.CARD_RADIUS,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
        )
        if picker_mode:
            content.ink = True
            content.on_click = lambda e, f=fid: toggle_select(f)
        elif not edit_mode[0]:
            # 普通网格模式：点卡片进入文件夹详情（看文件 / 加文件）
            content.ink = True
            content.on_click = lambda e, f=fid: open_folder(f)
        return content

    # ===== 编辑模式下：一个可投放的栅格格子（DragTarget，复用 grid_engine）=====
    def make_drop_cell(c, r):
        def on_acc(cc, rr, fid):
            layout = _get_layout()
            p = layout.get(fid, [cc, rr, KB_W, KB_H])
            w = int(p[2]) if len(p) > 2 and p[2] else KB_W
            h = int(p[3]) if len(p) > 3 and p[3] else KB_H
            nc = max(0, min(cc, NUM_COLS - w))
            layout[fid] = [nc, rr, w, h]
            _set_layout(layout)
            cell = drag_cells.get(fid)
            if cell is not None:
                cell.left = nc * dims["cell_w"]
                cell.top = rr * dims["cell_h"]
                cell.update()
            show_snack("位置已更新", ft.Colors.GREEN_400)
        return grid_engine.make_drop_cell(
            page, c, r, dims["cell_w"], dims["cell_h"],
            DRAG_GROUP, grid_engine.CELL_HL, on_accept=on_acc)

    # ===== 文件夹详情视图（文件清单 + 加文件 / 导入到此处 / 删文件）=====
    def build_detail_column(fid):
        info = next((x for x in database.list_knowledge_bases() if x[0] == fid), None)
        if info is None:
            return ft.Column([ft.Text("文件夹不存在", size=14, color=theme.TEXT_SECONDARY)])
        fname = info[1]

        back_btn = ft.Container(
            content=ft.Text("← 返回", size=13, color=theme.MAIN_COLOR),
            ink=True, padding=ft.Padding(10, 6, 10, 6), border_radius=10,
            bgcolor=theme.BG_SIDEBAR, on_click=lambda e: back_to_grid())
        ren_btn = grid_engine.make_icon(
            "✏️", lambda e, f=fid: show_rename_modal(f), "重命名文件夹")
        del_btn = grid_engine.make_icon(
            "🗑️", lambda e, f=fid: confirm_delete_kb(f, fname),
            "删除整个文件夹", danger=True)
        header_row = ft.Row(
            [back_btn, ft.Text("📁 " + fname, size=18, weight=ft.FontWeight.BOLD,
                                color=theme.TEXT_PRIMARY, expand=True),
             ren_btn, del_btn],
            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

        add_btn = ft.Container(
            content=ft.Text("➕ 添加文件", size=13, color=ft.Colors.WHITE),
            padding=ft.Padding(16, 8, 16, 8), border_radius=18,
            bgcolor=theme.MAIN_COLOR, ink=True,
            on_click=lambda e: add_file_to_folder(fid))
        import_btn = ft.Container(
            content=ft.Text("📥 导入文件夹到此处", size=13, color=theme.TEXT_PRIMARY),
            padding=ft.Padding(16, 8, 16, 8), border_radius=18,
            bgcolor=theme.BG_CARD, border=ft.Border.all(1, theme.DIVIDER_COLOR),
            ink=True, on_click=lambda e: import_folder_to(fid))
        action_row = ft.Row([add_btn, import_btn], spacing=8)

        sources = database.list_kb_sources(fid)
        if sources:
            src_controls = [build_source_row(fid, s[0], s[1], s[2], can_delete=True)
                                for s in sources]
        else:
            src_controls = [ft.Text("（这个文件夹还没有文件，点上方「➕ 添加文件」或「📥 导入文件夹到此处」）",
                                    size=12, color=theme.TEXT_SECONDARY, italic=True)]
        src_list = ft.Column(src_controls, spacing=4)

        return ft.Column(
            [header_row, ft.Container(height=10), action_row,
             ft.Container(height=10), src_list],
            spacing=0, width=compute_dims() or 800)

    # ===== 网格主体（Stack 绝对定位；底层网格线 + 编辑投放格 + 卡片）=====
    grid_stack = ft.Stack()
    grid_scroll = ft.Column(scroll=ft.ScrollMode.AUTO, expand=True, controls=[])

    def build_grid():
        grid_stack.controls.clear()
        drag_cells.clear()

        # 详情视图：直接把详情列放进可滚动容器，不走网格
        if current_folder[0] is not None:
            grid_scroll.controls = [build_detail_column(current_folder[0])]
            page.update()
            return

        folders = database.list_knowledge_bases()  # (id, name, created_at)
        if not folders:
            msg = ("还没有文件夹，点上方「📁 新建文件夹」建一个，或「📥 导入文件夹」一键导入。"
                    if not picker_mode else
                    "还没有文件夹，无法选择。请先返回创建文件夹。")
            grid_stack.controls.append(ft.Container(
                content=ft.Text(msg, size=14, color=theme.TEXT_SECONDARY),
                left=0, top=40))
            grid_stack.width = 400
            grid_stack.height = 120
            grid_scroll.controls = [grid_stack]
            page.update()
            return

        content_w = compute_dims()
        cell_w = dims["cell_w"]
        cell_h = dims["cell_h"]

        positions, grid_rows = resolve_positions(folders)
        content_h = grid_rows * cell_h

        # 底层网格线（复用 grid_engine）
        grid_engine.draw_grid_lines(
            grid_stack, grid_rows, cell_w, cell_h, content_w, content_h,
            NUM_COLS, grid_engine.GRID_LINE)

        # 编辑模式：铺满可投放格子
        if edit_mode[0]:
            for r in range(grid_rows):
                for c in range(NUM_COLS):
                    grid_stack.controls.append(make_drop_cell(c, r))

        # 文件夹卡片：按 col/row 绝对定位，浮在最上层
        for (fid, fname, fcreated) in folders:
            pos = positions.get(fid, (0, 0, KB_W, KB_H))
            card = build_card(fid, fname, fcreated, pos)
            left = pos[0] * cell_w
            top = pos[1] * cell_h
            if edit_mode[0]:
                drag = ft.Draggable(group=DRAG_GROUP, content=card, data=fid)
                cell = ft.Container(left=left, top=top, content=drag)
                grid_stack.controls.append(cell)
                drag_cells[fid] = cell
            else:
                grid_stack.controls.append(ft.Container(left=left, top=top, content=card))

        grid_stack.width = content_w
        grid_stack.height = content_h
        grid_scroll.controls = [grid_stack]
        page.update()

    # ===== 顶部栏（随视图 / 编辑模式变化）=====
    top_area = ft.Column([])

    def rebuild_top():
        controls = []
        if picker_mode:
            confirm_btn = ft.Container(
                content=ft.Text("✅ 确认", size=13, color=ft.Colors.WHITE),
                padding=ft.Padding(16, 8, 16, 8), border_radius=18,
                bgcolor=theme.MAIN_COLOR, ink=True, on_click=on_confirm)
            cancel_btn = ft.Container(
                content=ft.Text("取消", size=13, color=theme.TEXT_PRIMARY),
                padding=ft.Padding(16, 8, 16, 8), border_radius=18,
                bgcolor=theme.BG_SIDEBAR, ink=True, on_click=on_cancel)
            title = ft.Text("📁 文件夹 · 选择要用于本对话的资料",
                            size=24, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY)
            controls = [ft.Row([title, ft.Container(expand=True), cancel_btn, confirm_btn],
                             alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                             vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        ft.Container(height=8),
                        ft.Text("勾选要用于当前对话的文件夹，可多选；点「✅ 确认」返回对话。",
                                 size=12, color=theme.MAIN_COLOR)]
        elif current_folder[0] is not None:
            # 详情视图的头部已在详情列里，顶部不再重复
            controls = []
        else:
            new_btn = ft.Container(
                content=ft.Text("📁 新建文件夹", size=13, color=ft.Colors.WHITE),
                padding=ft.Padding(16, 8, 16, 8), border_radius=18,
                bgcolor=theme.MAIN_COLOR, ink=True,
                on_click=lambda e: show_create_folder_modal())
            import_btn = ft.Container(
                content=ft.Text("📥 导入文件夹", size=13, color=theme.TEXT_PRIMARY),
                padding=ft.Padding(16, 8, 16, 8), border_radius=18,
                bgcolor=theme.BG_CARD, border=ft.Border.all(1, theme.DIVIDER_COLOR),
                ink=True, on_click=lambda e: import_folder_new())
            if edit_mode[0]:
                edit_text = ft.Text("✅ 完成", size=13, color=ft.Colors.WHITE)
                edit_bg = theme.MAIN_COLOR
            else:
                edit_text = ft.Text("✏️ 编辑布局", size=13, color=theme.TEXT_PRIMARY)
                edit_bg = theme.BG_SIDEBAR
            edit_btn = ft.Container(
                content=edit_text, ink=True, padding=ft.Padding(12, 8, 12, 8),
                border_radius=18, bgcolor=edit_bg, on_click=toggle_edit)

            title = ft.Text("📁 文件夹", size=24, weight=ft.FontWeight.BOLD,
                            color=theme.TEXT_PRIMARY)
            controls = [ft.Row([title, ft.Container(expand=True), import_btn, new_btn, edit_btn],
                             alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                             vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        ft.Container(height=8),
                        drop_zone,
                        ft.Container(height=6),
                        ft.Text("点击卡片进入文件夹看文件；「✏️ 编辑布局」可拖动 / 调整卡片大小。",
                                 size=11, color=theme.TEXT_SECONDARY)]
        top_area.controls = controls
        top_area.update()

    # ===== 拖放区（仅普通网格模式，点击即多选上传，每个文件建成一个文件夹）=====
    drop_zone = ft.Container(
        content=ft.Column([
            ft.Text("📥 拖放文件到这里，或点击选择", size=14,
                     weight=ft.FontWeight.W_500, color=theme.MAIN_COLOR),
            ft.Text("支持 PDF / Word / Excel / TXT / MD，可一次选多个（每个文件会建成一个文件夹）",
                     size=12, color=theme.TEXT_SECONDARY),
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=4),
        padding=ft.Padding(24, 18, 24, 18),
        border=ft.Border.all(2, theme.MAIN_COLOR),
        border_radius=14, ink=True,
        on_click=lambda e: _pick_and_upload(),
        alignment=ft.Alignment(0, 0),
        visible=(not picker_mode),
    )

    # ===== 多选上传 / 加文件到文件夹 =====
    def _iter_supported(dir_path):
        for f in os.listdir(dir_path):
            ext = os.path.splitext(f)[1].lower()
            if ext in _SUPPORTED_EXT:
                yield os.path.join(dir_path, f)

    def do_upload(paths, target_kb=None):
        """把一批文件入库。target_kb 为空 → 每个文件各自建一个新文件夹；
        target_kb 给定 → 全部追加进该文件夹。失败的文件会提示，不阻断其它。"""
        if not paths:
            return

        def _worker():
            ok = 0
            fails = []
            for p in paths:
                try:
                    if target_kb is None:
                        base = os.path.splitext(os.path.basename(p))[0] or "文件夹"
                        kid = database.create_knowledge_base(base)
                    else:
                        kid = target_kb
                    n, _ = rag.ingest_file(kid, p)
                    if n <= 0:
                        if target_kb is None:
                            database.delete_knowledge_base(kid)  # 新建的空库顺手删掉
                        fails.append(os.path.basename(p))
                    else:
                        ok += 1
                except Exception as ex:
                    fails.append(f"{os.path.basename(p)}({str(ex)[:36]})")
            # 主线程刷新 + 提示
            def _done():
                build_grid()
                if fails:
                    show_snack(
                        f"已上传 {ok} 个；失败 {len(fails)} 个：{'、'.join(fails)[:80]}",
                        ft.Colors.ORANGE_600, duration=4000)
                else:
                    show_snack(f"已上传 {ok} 个文件", ft.Colors.GREEN_400)
            page.run_task(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _pick_and_upload():
        paths = tk_select_file(_FILE_TYPES, title="选择要入库的文件（可多选）", multiple=True)
        if paths:
            do_upload(paths)

    def add_file_to_folder(fid):
        paths = tk_select_file(_FILE_TYPES, title="选择要加入该文件夹的文件（可多选）",
                                multiple=True)
        if paths:
            do_upload(paths, target_kb=fid)

    # ===== 导入整个系统文件夹 =====
    def import_folder_new():
        """一键导入一个系统文件夹：自动建成一个新文件夹并入库其中全部资料。"""
        dir_path = tk_select_folder("选择要导入的文件夹")
        if not dir_path:
            return
        files = list(_iter_supported(dir_path))
        if not files:
            show_snack("该文件夹里没有支持的资料文件", ft.Colors.ORANGE_600)
            return
        name = os.path.basename(os.path.normpath(dir_path)) or "导入的文件夹"

        def _worker():
            kid = database.create_knowledge_base(name)
            ok = 0
            for p in files:
                try:
                    n, _ = rag.ingest_file(kid, p)
                    if n > 0:
                        ok += 1
                except Exception:
                    pass
            if ok == 0:
                database.delete_knowledge_base(kid)

            def _done():
                build_grid()
                if ok > 0:
                    show_snack(f"已从「{name}」导入 {ok} 个文件", ft.Colors.GREEN_400)
                else:
                    show_snack("没有成功导入任何文件", ft.Colors.ORANGE_600)
            page.run_task(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def import_folder_to(fid):
        """把某个系统文件夹里的资料，追加进【当前打开的】文件夹。"""
        dir_path = tk_select_folder("选择要导入到当前文件夹的资料夹")
        if not dir_path:
            return
        files = list(_iter_supported(dir_path))
        if not files:
            show_snack("该文件夹里没有支持的资料文件", ft.Colors.ORANGE_600)
            return

        def _worker():
            ok = 0
            for p in files:
                try:
                    n, _ = rag.ingest_file(fid, p)
                    if n > 0:
                        ok += 1
                except Exception:
                    pass

            def _done():
                build_grid()  # 详情视图会重绘文件清单
                show_snack(f"已导入 {ok} 个文件到当前文件夹", ft.Colors.GREEN_400)
            page.run_task(_done)

        threading.Thread(target=_worker, daemon=True).start()

    # ===== 视图切换：网格 ↔ 文件夹详情 =====
    def open_folder(fid):
        current_folder[0] = fid
        build_grid()
        rebuild_top()

    def back_to_grid():
        current_folder[0] = None
        build_grid()
        rebuild_top()

    # ===== 编辑布局开关 =====
    def toggle_edit(e=None):
        edit_mode[0] = not edit_mode[0]
        build_grid()
        rebuild_top()

    # ===== 选择模式：勾选 / 确认 / 取消 =====
    def toggle_select(fid):
        if fid in selected:
            selected.discard(fid)
        else:
            selected.add(fid)
        build_grid()  # 重建以刷新勾选样式

    def on_confirm(e):
        database.set_conversation_kbs(picker_conv_id, list(selected))
        page.open_chat(picker_conv_id)  # 跳回原对话（聊天页会重建并回显新选择）

    def on_cancel(e):
        page.open_chat(picker_conv_id)

    # ===== 删除来源文件确认 =====
    def confirm_delete_source(kb_id, source):
        def do_delete(e):
            database.delete_kb_chunks_for_source(kb_id, source)
            build_grid()
            show_snack(f"已删除文件「{source}」的分块", ft.Colors.GREEN_400)
        show_modal(
            page, title="删除这个文件？",
            body=ft.Text(f"将移除「{source}」在文件夹中的全部分块，不影响其他文件。",
                         size=13, color=theme.TEXT_SECONDARY),
            actions=[("取消", None),
                      ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400))],
        )

    # ===== 删除整个文件夹确认 =====
    def confirm_delete_kb(fid, name):
        def do_delete(e):
            database.delete_knowledge_base(fid)
            # 清掉它的布局记录，避免残留
            layout = _get_layout()
            if fid in layout:
                del layout[fid]
                _set_layout(layout)
            if current_folder[0] == fid:
                current_folder[0] = None
            build_grid()
            rebuild_top()
            show_snack(f"文件夹「{name}」已删除", ft.Colors.GREEN_400)
        show_modal(
            page, title="删除整个文件夹？",
            body=ft.Text(f"文件夹「{name}」及其全部分块都会被永久删除，且无法恢复。",
                         size=13, color=theme.TEXT_SECONDARY),
            actions=[("取消", None),
                      ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400))],
        )

    # ===== 重命名弹窗 =====
    def show_rename_modal(fid, current=None):
        cur = current
        if cur is None:
            info = next((x for x in database.list_knowledge_bases() if x[0] == fid), None)
            cur = info[1] if info else ""
        field = ft.TextField(value=cur, label="文件夹名称", width=360,
                             border_color=theme.MAIN_COLOR)
        def do_save(e):
            if not field.value or not field.value.strip():
                show_snack("名称不能为空", ft.Colors.ORANGE_600)
                return False
            database.rename_knowledge_base(fid, field.value.strip())
            build_grid()
            rebuild_top()
            show_snack("已重命名", ft.Colors.GREEN_400)
        show_modal(
            page, title="重命名文件夹", body=[field],
            actions=[("取消", None), ("保存", do_save, ft.ButtonStyle(color=ft.Colors.GREEN_400))],
            width=400,
        )

    # ===== 新建文件夹弹窗 =====
    def show_create_folder_modal():
        field = ft.TextField(label="文件夹名称（如：合同模板）", width=360,
                             border_color=theme.MAIN_COLOR,
                             hint_text="建好后点卡片进去加文件")
        def do_save(e):
            name = (field.value or "").strip()
            if not name:
                show_snack("名称不能为空", ft.Colors.ORANGE_600)
                return False
            fid = database.create_knowledge_base(name)
            open_folder(fid)  # 直接进详情，方便马上加文件
            show_snack(f"已创建文件夹「{name}」", ft.Colors.GREEN_400)
        show_modal(
            page, title="新建文件夹", body=[field],
            actions=[("取消", None), ("创建", do_save, ft.ButtonStyle(color=ft.Colors.GREEN_400))],
            width=400,
        )

    # ===== 调整卡片尺寸弹窗（复用 grid_engine）=====
    def show_resize_modal(fid, cw, ch):
        def on_save(nw, nh):
            layout = _get_layout()
            old = layout.get(fid, [0, 0, cw, ch])
            oc, orr = int(old[0] or 0), int(old[1] or 0)
            nc = max(0, min(oc, NUM_COLS - nw))
            layout[fid] = [nc, orr, nw, nh]
            # 把被放大后新尺寸压到的其它卡片位置清掉，让它们在重排时自动让开，
            # 否则新卡片会盖住相邻卡片，看起来像「卡片直接消失」。
            for other, p in list(layout.items()):
                if other == fid or not (isinstance(p, (list, tuple)) and len(p) >= 2):
                    continue
                oc2, or2 = int(p[0] or 0), int(p[1] or 0)
                ow2 = int(p[2]) if len(p) > 2 and p[2] else KB_W
                oh2 = int(p[3]) if len(p) > 3 and p[3] else KB_H
                overlap = not (nc + nw <= oc2 or oc2 + ow2 <= nc
                               or orr + nh <= or2 or or2 + oh2 <= orr)
                if overlap:
                    del layout[other]   # 删除其位置 → resolve_positions 第二遍自动找新空位
            _set_layout(layout)
            build_grid()
            show_snack(f"尺寸已调整为 {nw}×{nh}", ft.Colors.GREEN_400)
        grid_engine.show_resize_modal(page, "调整卡片尺寸", cw, ch, NUM_COLS, on_save=on_save)

    # ===== 首次构建 =====
    build_grid()
    rebuild_top()

    # 窗口缩放重排：复用 history 的全局包装器机制
    if not getattr(page, "_history_resize_wrapped", False):
        _global_prev = getattr(page, "on_resize", None)

        async def _history_resize_wrapper(e=None):
            if _global_prev is not None:
                try:
                    _global_prev(e)
                except Exception:
                    pass
            cur = getattr(page, "_history_build_grid", None)
            if cur is not None:
                try:
                    cur()
                except Exception:
                    pass

        page.on_resize = _history_resize_wrapper
        page._history_resize_wrapped = True
    page._history_build_grid = build_grid

    # 首帧渲染后用最外层容器的真实宽度再算一次（修正构建期估算误差）
    async def re_measure(e=None):
        try:
            build_grid()
        except Exception:
            pass
    page.run_task(re_measure)

    # 组装页面
    view_container = ft.Container(
        content=ft.Column([top_area, ft.Container(height=10),
                           ft.Container(expand=True, content=grid_scroll)],
                          expand=True, spacing=0),
        expand=True, bgcolor=theme.BG_WHITE, padding=ft.Padding(40, 40, 40, 40),
    )
    return view_container
