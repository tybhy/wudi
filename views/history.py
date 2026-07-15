"""无敌 AI — 历史对话页面（绝对定位栅格 + 编辑模式拖拽 + 重命名 + 搜索）

从数据库读取所有对话，按 card_col/card_row「绝对坐标」渲染：
- 每张卡片严格放在 (col×格宽, row×格高) 处，尺寸变化不会互相挤位（卡片钉在原位）
- 整页坐标纸式网格背景，卡片浮在网格线之上
- 栅格列宽 COL_W 动态计算 = (内容区可用宽 − 间距) / 8，随窗口/侧边栏伸缩自动重排，横向严丝合缝
- 「编辑模式」下卡片可拖拽移动：用 Flet 的 Draggable + DragTarget（非 GestureDetector 的 pan，
  后者在 0.85.3 实测不跟手），拖到哪个格子就把 card_col/card_row 写库到哪
- 平时（非编辑模式）点卡片进入对话、可导出；✏️ 重命名、⤢ 改尺寸、🗑️ 删除
  仅在「编辑布局」模式下出现（参考技能网格做法），避免小卡片被塞爆、也防误触；🔍 顶部搜索实时筛选
"""

import flet as ft
import theme
import database
import exporters
from components.modal import show_modal, show_snack as _modal_show_snack
from utils.tk_dialogs import tk_save_file as _tk_save_file
import utils.time as time
import grid_engine  # 复用公共栅格引擎（与技能页同一份实现）

# 栅格尺寸常量（行高/间距固定；列宽为动态，见 dims）
NUM_COLS = 8          # 栅格总列数（卡片列坐标 0..7，尺寸列数 1..8）
ROW_H = 100           # 单格高（固定）
GAP = 10              # 卡片/格子间距
GRID_LINE = "#E6E9ED"  # 网格线颜色（浅灰蓝）
DRAG_GROUP = "history_cards"  # Draggable / DragTarget 分组名
CELL_HL = "#3391A7F0"  # 拖拽悬停时格子高亮色（半透明主题蓝）
DEFAULT_COL_W = 120   # 内容区宽度未知时的回退列宽（约 1200 窗口下的值）


# ===== 搜索命中高亮 / 悬停预览 辅助函数 =====
def _hl_spans(text, keyword, size, color):
    """生成 RichText 的 spans：命中 keyword 处用主题色+加粗，其余普通色。无命中返回 None。"""
    if not keyword or not text:
        return None
    low_t, low_k = text.lower(), keyword.lower()
    spans = []
    i = 0
    idx = low_t.find(low_k)
    if idx == -1:
        return None
    while idx != -1:
        if idx > i:
            spans.append(ft.TextSpan(text[i:idx], ft.TextStyle(color=color, size=size)))
        spans.append(ft.TextSpan(
            text[idx:idx + len(keyword)],
            ft.TextStyle(color=theme.MAIN_COLOR, weight=ft.FontWeight.BOLD, size=size)))
        i = idx + len(keyword)
        idx = low_t.find(low_k, i)
    if i < len(text):
        spans.append(ft.TextSpan(text[i:], ft.TextStyle(color=color, size=size)))
    return spans


def _highlight(text, keyword, size, color, **kw):
    """命中高亮文本：有 keyword 命中返回带 spans 的 Text（高亮），否则普通 Text。

    注：Flet 0.85.3 没有 ft.RichText，富文本靠 ft.Text(spans=[...]) 实现。
    """
    spans = _hl_spans(text, keyword, size, color)
    if spans is None:
        return ft.Text(text, size=size, color=color, **kw)
    return ft.Text(spans=spans, **kw)


def _snippet_context(snippet, keyword, ctx=26):
    """返回卡片内展示的命中片段（含 keyword 前后若干字）；不含 keyword 则返回前若干字。"""
    if not snippet:
        return ""
    if keyword and keyword.lower() in snippet.lower():
        idx = snippet.lower().find(keyword.lower())
        s = max(0, idx - ctx)
        e = min(len(snippet), idx + len(keyword) + ctx)
        piece = snippet[s:e]
        return ("…" if s > 0 else "") + piece + ("…" if e < len(snippet) else "")
    return snippet[:60] + ("…" if len(snippet) > 60 else "")


def _build_card_tooltip(snippet, name):
    """悬停浮层文本：对话名 + 最近一条消息前几句。"""
    base = (snippet or "").strip()
    if not base:
        base = "（暂无消息内容）"
    if len(base) > 140:
        base = base[:140] + "…"
    return f"💬 {name}\n— 最近消息 —\n{base}"


def build_history_view(page: ft.Page, on_open_chat=None, sidebar=None, app_win_w=None):
    """构建历史对话页面（绝对定位栅格 + 编辑模式）"""

    keyword_box = [""]
    edit_mode = [False]   # 是否处于「编辑布局」模式
    batch_mode = [False]  # 是否处于「批量选择」模式（勾选多张卡片做批量删除/导出）
    selected_ids = set()  # 批量模式下已勾选的对话 id

    # 侧边栏状态：用它真实宽度（展开 240 / 折叠 56）算出内容区可见宽，保证横向严丝合缝
    sidebar_container = sidebar.container if sidebar is not None else None

    # 把「侧边栏折叠/展开」也接上：切换后自动重排栅格（用一次包裹，避免重复绑定）
    if sidebar is not None and not getattr(sidebar, "_history_wrapped", False):
        _orig_toggle = sidebar._on_toggle
        def _wrapped_toggle(e):
            _orig_toggle(e)
            try:
                # 转发到「当前」页面的栅格构建器（history 与 skills 共用此属性），
                # 侧边栏折叠/展开时两个页面都能自动重排。
                g = getattr(page, "_history_build_grid", None)
                if g is not None:
                    page.run_task(g)
            except Exception:
                pass
        sidebar._on_toggle = _wrapped_toggle
        try:
            sidebar._rebuild()  # 让当前折叠按钮立即使用 wrapped 处理器（消除一次延迟）
        except Exception:
            pass
        sidebar._history_wrapped = True

    # 动态尺寸（build_grid 每次重算，让 8 列恰好等分可用宽度）
    dims = {
        "col_w": DEFAULT_COL_W,
        "cell_w": DEFAULT_COL_W + GAP,
        "cell_h": ROW_H + GAP,
    }

    def load_conversations(keyword=""):
        """从数据库读取对话列表（排除助手系统对话）。
        支持按名称筛选；有关键词时同时搜索对话内容（messages.content），
        让用户能搜到「那句话在哪个对话里」。
        返回 8 列：额外带一条「片段」(snippet) —— 无关键词时为最后一条消息，
        有关键词时为含关键词的最后一条消息，供悬停预览与命中高亮使用。"""
        with database.get_db_context() as conn:
            if keyword:
                like = f"%{keyword}%"
                rows = conn.execute(
                    """SELECT DISTINCT c.id, c.name, c.created_at,
                              c.card_col, c.card_row, c.card_width, c.card_height,
                              (SELECT content FROM messages
                                 WHERE conversation_id = c.id AND content LIKE ?
                                 ORDER BY id DESC LIMIT 1) AS snippet
                       FROM conversations c
                       LEFT JOIN messages m ON m.conversation_id = c.id
                       WHERE c.id != '__assistant__'
                         AND (c.name LIKE ? OR m.content LIKE ?)
                       ORDER BY c.card_row, c.card_col""",
                    (like, like, like),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT id, name, created_at, card_col, card_row,
                              card_width, card_height,
                              (SELECT content FROM messages
                                 WHERE conversation_id = c.id
                                 ORDER BY id DESC LIMIT 1) AS snippet
                       FROM conversations c
                       WHERE id != '__assistant__'
                       ORDER BY card_row, card_col"""
                ).fetchall()
        return rows

    def show_snack(text, color=None):
        # 复用公共 SnackBar 实现（两步 update 规避 Flet 0.85.3 不弹出）
        _modal_show_snack(page, text, color)

    # 复用 utils.tk_dialogs.tk_save_file（见模块顶部导入的 _tk_save_file 别名）

    def export_this_conversation(cid):
        """把单个对话导出（弹出格式选择）"""
        _open_export_modal([cid])

    # ===== 导出：格式选择弹窗（Word/Excel/PDF/Markdown/JSON/TXT）=====
    def _open_export_modal(conv_ids):
        """弹出格式选择弹窗（复用公共 show_modal）；选定后调用 _do_export 真正导出。"""
        if not conv_ids:
            show_snack("请先选择要导出的对话", ft.Colors.ORANGE_600)
            return

        def _pick(fmt):
            def _handler(e):
                close_modal()
                _do_export(conv_ids, fmt)
            return _handler

        fmt_items = list(exporters.FORMATS.items())  # [(key, (label, ext)), ...]
        grid = ft.Column(spacing=8)
        grid.controls = [
            ft.Row([ft.ElevatedButton(f"{label}（{ext}）", on_click=_pick(key), width=165)
                       for key, (label, ext) in fmt_items[i:i + 2]],
                  spacing=10)
            for i in range(0, len(fmt_items), 2)
        ]
        modal, close_modal = show_modal(
            page,
            title="选择导出格式",
            body=grid,
            actions=[("取消", None)],
            width=380,
        )

    def _do_export(conv_ids, fmt):
        """真正执行导出：弹出原生保存对话框 → 调 exporters → SnackBar 反馈。"""
        label, ext = exporters.FORMATS[fmt]
        file_types = [(f"{label} 文件", f"*{ext}"), ("所有文件", "*.*")]
        path = _tk_save_file(file_types, title=f"导出为 {label}",
                             default_name="wudi_export" + ext, defaultextension=ext)
        if not path:
            return
        ok, msg = exporters.export_conversations(conv_ids, fmt, path)
        if ok:
            show_snack(f"已导出 {len(conv_ids)} 个对话为 {label}", ft.Colors.GREEN_400)
        else:
            show_snack(msg or "导出失败", ft.Colors.RED_400)

    # ===== 批量选择模式：勾选多张卡片 → 批量删除 / 批量导出 =====
    def toggle_select(cid):
        """勾选 / 取消勾选某张卡片"""
        if cid in selected_ids:
            selected_ids.discard(cid)
        else:
            selected_ids.add(cid)
        build_grid()
        update_batch_bar()

    def update_batch_bar():
        """刷新批量操作栏的可见性与计数（批量模式才显示）"""
        batch_bar.visible = batch_mode[0]
        if batch_mode[0]:
            count_text.value = f"已选 {len(selected_ids)} 项"
        page.update()

    def enter_batch(e=None):
        """进入批量选择模式（与编辑模式互斥）"""
        edit_mode[0] = False
        edit_btn_text.value = "✏️ 编辑布局"
        edit_btn.bgcolor = theme.BG_SIDEBAR
        edit_btn_text.color = theme.TEXT_PRIMARY
        edit_hint.visible = False
        batch_mode[0] = True
        selected_ids.clear()
        build_grid()
        update_batch_bar()

    def exit_batch(e=None):
        """退出批量选择模式"""
        batch_mode[0] = False
        selected_ids.clear()
        build_grid()
        update_batch_bar()

    def batch_delete():
        """批量删除已勾选的对话（带确认）"""
        if not selected_ids:
            return
        ids = list(selected_ids)

        def _do():
            database.delete_conversations(ids)
            selected_ids.clear()
            build_grid()
            update_batch_bar()
            if sidebar is not None:
                sidebar._rebuild()
            show_snack(f"已删除 {len(ids)} 个对话", ft.Colors.GREEN_400)

        show_confirm_modal(
            "确认批量删除？",
            f"将永久删除选中的 {len(ids)} 个对话，且无法恢复。",
            _do, confirm_text="删除",
        )

    def batch_export():
        """批量导出已勾选的对话（弹格式选择）"""
        if not selected_ids:
            show_snack("请先勾选要导出的对话", ft.Colors.ORANGE_600)
            return
        _open_export_modal(list(selected_ids))

    def export_all():
        """一键导出全部对话（弹格式选择）"""
        ids = database.get_all_conversation_ids()
        if not ids:
            show_snack("没有可导出的对话", ft.Colors.ORANGE_600)
            return
        _open_export_modal(ids)

    # ===== 删除确认弹窗（统一用 components.modal.show_modal）=====
    def show_confirm_modal(title, content, on_confirm, confirm_text="删除"):
        show_modal(
            page,
            title=title,
            body=ft.Text(content, size=13, color=theme.TEXT_SECONDARY),
            actions=[
                ("取消", None),
                (confirm_text, lambda e: on_confirm(),
                 ft.ButtonStyle(color=ft.Colors.RED_400)),
            ],
        )

    def delete_conversation(cid):
        database.delete_conversation(cid)
        build_grid()
        if sidebar is not None:
            sidebar._rebuild()
        show_snack("对话已删除", ft.Colors.GREEN_400)

    def confirm_delete(cid, cname):
        show_confirm_modal(
            "确认删除对话？",
            f"「{cname}」将被永久删除，且无法恢复。",
            lambda: delete_conversation(cid),
            confirm_text="删除",
        )

    # ===== 重命名弹窗（统一用 show_modal）=====
    def show_rename_modal(cid, current_name):
        name_field = ft.TextField(value=current_name, label="对话名称", width=300,
                                  border_color=theme.MAIN_COLOR)

        def do_rename(e):
            new_name = name_field.value.strip() or current_name
            database.rename_conversation(cid, new_name)
            build_grid()
            show_snack("已重命名", ft.Colors.GREEN_400)

        show_modal(
            page,
            title="重命名对话",
            body=[name_field],
            actions=[
                ("取消", None),
                ("保存", do_rename, ft.ButtonStyle(color=ft.Colors.GREEN_400)),
            ],
        )

    # ===== 尺寸调整（⤢ 按钮 → 弹窗输入列×行，复用 grid_engine.show_resize_modal）=====
    def show_resize_modal(cid, cw, ch):
        def on_save(nw, nh):
            with database.get_db_context() as conn:
                conn.execute("UPDATE conversations SET card_width=?, card_height=? WHERE id=?", (nw, nh, cid))
                conn.commit()
            build_grid()
            show_snack(f"尺寸已调整为 {nw}×{nh}", ft.Colors.GREEN_400)
        grid_engine.show_resize_modal(page, "调整卡片尺寸", cw, ch, NUM_COLS, on_save=on_save)

    # ===== 卡片本体（绝对定位；编辑模式下点击不进对话，改由外层 Draggable 拖拽）=====
    def build_card(cid, name, created_at, w, h, snippet="", keyword="",
                   batch=False, selected=False, on_toggle=None):
        col_w = dims["col_w"]
        cell_w = dims["cell_w"]
        card_w = w * col_w + (w - 1) * GAP
        card_h = h * ROW_H + (h - 1) * GAP
        display_time = time.format_iso(created_at)

        def on_open(e):
            if on_open_chat:
                on_open_chat(cid)

        # 操作按钮：紧凑图标（emoji），整行右对齐、不换行。
        # 之前「文字按钮」在窄卡片里塞不下 4 个中文字被迫换行 → 排版崩；
        # 更早「图标+END+wrap」又会被右侧裁掉。这里改用：
        #   1) 不换行（wrap=False）  2) 右对齐（END）  3) 按卡片宽度自适应图标大小
        # 窄卡片用更小图标，保证「导出」等按钮永远在卡片内、不被裁掉。
        narrow = card_w < 110

        # 导出按钮：始终保留（无论哪个模式都可导出，符合「导出时保留」）
        export_btn = grid_engine.make_icon("📤", lambda e, c=cid: export_this_conversation(c), "导出", narrow=narrow)

        # 重命名 / 缩放 / 删除：仅在「编辑布局」模式下显示（参考技能网格做法），
        # 平时小卡片只留「导出」一个按钮，避免被塞爆、也防止误触。
        if edit_mode[0]:
            rename_btn = grid_engine.make_icon("✏️", lambda e, c=cid, n=name: show_rename_modal(c, n), "重命名", narrow=narrow)
            resize_btn = grid_engine.make_icon("⤢", lambda e, c=cid, cw=w, ch=h: show_resize_modal(c, cw, ch), "调整尺寸", narrow=narrow)
            del_btn    = grid_engine.make_icon("🗑️", lambda e, c=cid, n=name: confirm_delete(c, n), "删除", danger=True, narrow=narrow)
            action_btns = [rename_btn, resize_btn, del_btn, export_btn]
        else:
            action_btns = [export_btn]

        # 上半部分：头像 + 名称 + 时间（占满剩余空间，点击进入对话）；
        # 编辑模式禁用点击；批量模式改为「勾选切换」；搜索时名称命中关键词高亮
        name_view = _highlight(name, keyword, 13, theme.TEXT_PRIMARY,
                               max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

        # 批量模式：头部左侧加一个勾选指示器（选中显示 ✓）
        head_children = []
        if batch:
            head_children.append(
                ft.Container(
                    width=18, height=18, border_radius=9,
                    border=ft.Border.all(1.5, theme.MAIN_COLOR),
                    bgcolor=theme.MAIN_COLOR if selected else theme.BG_WHITE,
                    alignment=ft.Alignment(0, 0),
                    content=ft.Text("✓", size=11, color=ft.Colors.WHITE) if selected else None,
                )
            )
        head_children.append(
            ft.Container(content=ft.Text("💬", size=14), width=28, height=28, border_radius=14,
                         bgcolor=theme.BG_SIDEBAR, alignment=ft.Alignment(0, 0)))
        head_children.append(ft.Container(expand=True, content=name_view))

        # 三种模式下的点击行为 + 提示
        if edit_mode[0]:
            top_on_click, top_ink, tip = None, False, "拖拽移动位置"
        elif batch:
            top_on_click, top_ink, tip = on_toggle, True, "点击选择 / 取消"
        else:
            top_on_click, top_ink, tip = on_open, True, _build_card_tooltip(snippet, name)

        top_zone = ft.Container(
            content=ft.Column([
                ft.Row(head_children, spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Container(height=4),
                ft.Text(display_time, size=10, color=theme.TEXT_SECONDARY),
            ], spacing=0),
            on_click=top_on_click,
            ink=top_ink, expand=True,
            # 注：Flet 0.85.3 的 tooltip 不会从子控件冒泡到父控件，
            # 所以预览必须直接挂到 top_zone（用户最常悬停的卡片头部区域）。
            tooltip=tip,
        )

        # 搜索时：在名称下方追加一行「命中片段」（含关键词上下文并高亮），
        # 让用户一眼定位到那句话。平时不显示，避免挤占卡片空间。
        inner = [top_zone, ft.Container(height=4)]
        if keyword:
            disp = _snippet_context(snippet, keyword)
            if disp:
                inner.append(_highlight(
                    disp, keyword, 11, theme.TEXT_SECONDARY,
                    max_lines=2, overflow=ft.TextOverflow.ELLIPSIS))

        # 边框：编辑模式(可拖拽) / 批量已选 → 主题色描边；其余 → 浅灰描边
        if edit_mode[0] or (batch and selected):
            card_border = ft.Border.all(2, theme.MAIN_COLOR)
        else:
            card_border = ft.Border.all(1, theme.DIVIDER_COLOR)

        card_content = ft.Container(
            content=ft.Column(inner + [
                ft.Row(action_btns,
                       spacing=(1 if narrow else 2), wrap=False,
                       alignment=ft.MainAxisAlignment.END, expand=True),
            ], spacing=0),
            width=card_w, height=card_h,
            border=card_border, border_radius=10,
            bgcolor=theme.BG_WHITE, padding=10,
            shadow=ft.BoxShadow(blur_radius=6, color="#15000000"),
            # 搜索片段可能让内容超出卡片高度，裁掉溢出避免压到下方卡片
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            # 悬停浮层：显示对话名 + 最近一条消息前几句
            tooltip=_build_card_tooltip(snippet, name),
        )
        return card_content

    # ===== 编辑模式：一个可投放的栅格格子（DragTarget，复用 grid_engine）=====
    def make_drop_cell(c, r):
        # 放下时：读卡片宽度做右侧越界钳制 → 写库 → 只移动单卡定位 Container（不全量重建）
        def on_acc(cc, rr, cid):
            with database.get_db_context() as conn:
                row = conn.execute("SELECT card_width FROM conversations WHERE id=?", (cid,)).fetchone()
                cw = max(1, int(row[0] or 1)) if row else 1
                nc = cc
                if nc + cw > NUM_COLS:      # 防止卡片右侧超出栅格
                    nc = max(0, NUM_COLS - cw)
                conn.execute("UPDATE conversations SET card_col=?, card_row=? WHERE id=?", (nc, rr, cid))
                conn.commit()
            cell = drag_cells.get(cid)
            if cell is not None:
                cell.left = nc * dims["cell_w"]
                cell.top = rr * dims["cell_h"]
                cell.update()
            show_snack("位置已更新", ft.Colors.GREEN_400)
        return grid_engine.make_drop_cell(
            page, c, r, dims["cell_w"], dims["cell_h"],
            DRAG_GROUP, CELL_HL, on_accept=on_acc)

    # ===== 栅格主体（Stack 绝对定位；底层网格线 + [编辑]投放格 + 卡片）=====
    grid_stack = ft.Stack()
    drag_cells = {}  # 编辑模式：卡片 id → 定位 Container 的映射，用于拖拽后只移动单卡、不全量重建

    def build_grid():
        # ---- 1) 先读数据、算出网格需要多少行（与宽度无关，用于判断是否真出现纵向滚动条）----
        grid_stack.controls.clear()
        drag_cells.clear()   # 编辑模式卡片定位映射随之清空，下次重建重新登记
        convs = load_conversations(keyword_box[0])

        parsed = []
        max_row = 0
        for (cid, name, created_at, col, row, w, h, snippet) in convs:
            col = max(0, int(col or 0))
            row = max(0, int(row or 0))
            w = max(1, int(w or 1))
            h = max(1, int(h or 1))
            parsed.append((cid, name, created_at, col, row, w, h, snippet or ""))
            max_row = max(max_row, row + h)
        grid_rows = max(6, max_row + (3 if edit_mode[0] else 1))  # 编辑模式多留空行方便下拖
        cell_h = ROW_H + GAP
        content_h = grid_rows * cell_h

        # ---- 2) 真实窗口宽/高（优先 app_win_w，其次 page.window，最后兜底）----
        def _pick(key, fallback):
            v = 0
            if app_win_w is not None:
                try:
                    v = int(app_win_w.get(key, 0) or 0)
                except Exception:
                    v = 0
            if v < 100:
                try:
                    v = int(getattr(page.window, "width" if key == "w" else "height", 0) or 0)
                except Exception:
                    v = 0
            return v if v >= 100 else fallback
        win_w = _pick("w", 1200)
        win_h = _pick("h", 800)

        # ---- 3) 侧边栏真实宽（240 展开 / 56 折叠）----
        pad_w = 80  # view_container 左右 padding 各 40
        sidebar_w = theme.SIDEBAR_WIDTH
        if sidebar_container is not None:
            try:
                sw = int(getattr(sidebar_container, "width", 0) or 0)
                if sw > 0:
                    sidebar_w = sw
            except Exception:
                pass

        # ---- 4) 计算可用宽度 ----
        # 关键修正：Flet 桌面端的滚动条是「叠加式」的（ScrollMode.AUTO 在桌面等价于
        # ft.Scrollbar(thickness=None)），不占用布局宽度、只在滚动时浮现在内容之上。
        # 因此【绝不能】为它预留宽度——原代码在纵向溢出时减掉 16px，反而让网格右缩 16px，
        # 与右侧留白形成「没封口」的缺口（这正是问题根源）。滚动条宽度恒为 0。
        # 可用宽度优先取渲染后的真实内容区宽度（view_container.width 已扣去自身左右各 40 的 padding），
        # 否则回退到窗口估算，保证 8 列横向严丝合缝铺满、右侧真正封口。
        scrollbar_w = 0

        if view_container is not None:
            try:
                vw = int(view_container.width or 0)
            except Exception:
                vw = 0
            if vw >= 200:
                avail_w = vw - pad_w            # 真实内容区宽（view_container 含左右各 40 padding）
            else:
                avail_w = win_w - sidebar_w - pad_w
        else:
            avail_w = win_w - sidebar_w - pad_w
        if avail_w < 200:
            avail_w = 200

        # ---- 5) 列宽用浮点精确等分，8 列 + 7 间距严丝合缝铺满 avail_w（复用 grid_engine）----
        col_w, cell_w, _, content_w = grid_engine.compute_dims(avail_w, NUM_COLS, GAP, ROW_H)
        dims["col_w"] = col_w
        dims["cell_w"] = cell_w
        dims["cell_h"] = cell_h
        cell_w = dims["cell_w"]

        if not convs:
            grid_stack.controls.append(ft.Container(
                content=ft.Text(
                    "还没有对话记录，去「新建对话」开始吧" if not keyword_box[0] else "没有匹配的对话",
                    size=14, color=theme.TEXT_SECONDARY),
                left=0, top=40))
            grid_stack.width = content_w
            grid_stack.height = 200
            page.update()
            return

        # 1) 底层网格线（竖线 + 横线），复用 grid_engine（最右/最下钳进 Stack 内防被裁）
        grid_engine.draw_grid_lines(
            grid_stack, grid_rows, cell_w, cell_h, content_w, content_h, NUM_COLS, GRID_LINE)

        # 2) 编辑模式：铺满可投放格子（DragTarget）
        if edit_mode[0]:
            for r in range(grid_rows):
                for c in range(NUM_COLS):
                    grid_stack.controls.append(make_drop_cell(c, r))

        # 3) 卡片：按 col/row 绝对定位，浮在最上层
        for (cid, name, created_at, col, row, w, h, snippet) in parsed:
            card = build_card(
                cid, name, created_at, w, h, snippet=snippet, keyword=keyword_box[0],
                batch=batch_mode[0], selected=(cid in selected_ids),
                on_toggle=(lambda e, c=cid: toggle_select(c)) if batch_mode[0] else None,
            )
            left = col * cell_w
            top = row * cell_h
            if edit_mode[0]:
                # Draggable 放进定位 Container；data 存卡片 id，供 DragTarget 回读
                # 不传 content_feedback，用默认拖拽影像（Flet 自动生成 content 副本，避免同一控件两个父）
                drag = ft.Draggable(group=DRAG_GROUP, content=card, data=cid)
                cell = ft.Container(left=left, top=top, content=drag)
                grid_stack.controls.append(cell)
                drag_cells[cid] = cell   # 登记，供拖拽接受后只移动单卡，避免全量重建
            else:
                grid_stack.controls.append(ft.Container(left=left, top=top, content=card))

        grid_stack.width = content_w
        grid_stack.height = content_h
        page.update()

    # ===== 窗口缩放重排：全局只挂一次，转发到「当前」history 实例的 build_grid =====
    # 旧实现每次进入历史页都重新 page.on_resize = on_resize 且链式套用 _prev，
    # 导致第 N 次进入后单个缩放事件触发 N 次 build_grid()，越用越卡。
    # 新方案：首次进入时挂一个稳定的包装器（只挂一次），它
    #   1) 调用 main.py 的全局宽度追踪器（更新 app_win_w，原 on_resize 里那段逻辑）；
    #   2) 转发调用 page._history_build_grid（由本页每次进入时设为当前的 build_grid）。
    # 离开历史页时由 main.switch_page 把 page._history_build_grid 置 None，缩放不再触发 build_grid。
    if not getattr(page, "_history_resize_wrapped", False):
        _global_prev = getattr(page, "on_resize", None)  # 首次进入时必为 main 的 _track_window_size
        async def _history_resize_wrapper(e=None):
            if _global_prev is not None:
                try:
                    _global_prev(e)   # 同步：main 追踪器负责更新 app_win_w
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
    # 登记「当前」实例的 build_grid，供包装器转发（离开页时由 main 置 None）
    page._history_build_grid = build_grid

    def on_search(e):
        keyword_box[0] = (search_box.value or "").strip()
        build_grid()

    search_box = ft.TextField(
        hint_text="🔍 搜索对话名称…", width=260, height=40,
        on_change=on_search, border_radius=20,
        content_padding=ft.Padding(12, 0, 12, 0),
    )

    # ===== 编辑模式开关按钮 =====
    edit_btn_text = ft.Text("✏️ 编辑布局", size=13, color=theme.TEXT_PRIMARY)
    edit_btn = ft.Container(
        content=edit_btn_text, ink=True, padding=ft.Padding(12, 8, 12, 8),
        border_radius=18, bgcolor=theme.BG_SIDEBAR,
    )
    edit_hint = ft.Text("拖拽卡片可改变位置，完成后点「✅ 完成」", size=12,
                        color=theme.MAIN_COLOR, visible=False)

    # 最外层视图容器占位（return 时赋真实对象）；供 build_grid 读取真实内容区宽度
    view_container = None

    def toggle_edit(e=None):
        edit_mode[0] = not edit_mode[0]
        # 编辑模式与批量模式互斥：进入/退出编辑时关闭批量模式
        batch_mode[0] = False
        selected_ids.clear()
        if edit_mode[0]:
            edit_btn_text.value = "✅ 完成"
            edit_btn.bgcolor = theme.MAIN_COLOR
            edit_btn_text.color = ft.Colors.WHITE
            edit_hint.visible = True
        else:
            edit_btn_text.value = "✏️ 编辑布局"
            edit_btn.bgcolor = theme.BG_SIDEBAR
            edit_btn_text.color = theme.TEXT_PRIMARY
            edit_hint.visible = False
        build_grid()
        update_batch_bar()

    edit_btn.on_click = toggle_edit

    # ===== 批量操作栏（批量模式下显示：计数 + 批量导出 / 删除 / 取消）=====
    count_text = ft.Text("已选 0 项", size=13, color=theme.TEXT_PRIMARY)
    batch_bar = ft.Row([
        count_text,
        ft.Container(expand=True),
        ft.TextButton("📤 批量导出", on_click=lambda e: batch_export()),
        ft.TextButton("🗑 批量删除", on_click=lambda e: batch_delete(),
                      style=ft.ButtonStyle(color=ft.Colors.RED_400)),
        ft.TextButton("取消", on_click=exit_batch),
    ], visible=False, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    # ===== 「多选」模式开关 =====
    batch_btn_text = ft.Text("☑ 多选", size=13, color=theme.TEXT_PRIMARY)
    batch_btn = ft.Container(content=batch_btn_text, ink=True,
                             padding=ft.Padding(12, 8, 12, 8), border_radius=18,
                             bgcolor=theme.BG_SIDEBAR)
    batch_btn.on_click = lambda e: (enter_batch() if not batch_mode[0] else exit_batch())

    # ===== 「导出全部」按钮 =====
    export_all_btn = ft.Container(
        content=ft.Text("📦 导出全部", size=13, color=theme.TEXT_PRIMARY), ink=True,
        padding=ft.Padding(12, 8, 12, 8), border_radius=18, bgcolor=theme.BG_SIDEBAR)
    export_all_btn.on_click = lambda e: export_all()

    # 首次进入：整理历史遗留数据（早期卡片都默认在 (0,0) 会重叠）
    with database.get_db_context() as conn:
        database.ensure_no_overlap(conn)

    # 页面级 resize 已在 on_resize 定义处绑定（含链式调用全局宽度追踪器）
    build_grid()

    # 首帧渲染后用最外层容器的真实宽度再算一次（修正构建期估算误差，确保横向严丝合缝）
    async def re_measure(e=None):
        try:
            build_grid()
        except Exception:
            pass
    page.run_task(re_measure)

    grid_scroll = ft.Column(
        scroll=ft.ScrollMode.AUTO, expand=True,
        controls=[grid_stack],
    )

    # 最外层视图容器：expand 到内容区，渲染后 .width 即真实内容区宽（供 build_grid 测量对齐）
    view_container = ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Text("🕐 任务", size=24, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY),
                ft.Container(expand=True),
                export_all_btn,
                batch_btn,
                edit_btn,
                search_box,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=6),
            edit_hint,
            batch_bar,
            ft.Container(height=10),
            ft.Container(expand=True, content=grid_scroll),
        ], expand=True, spacing=0),
        expand=True, bgcolor=theme.BG_WHITE, padding=ft.Padding(40, 40, 40, 40),
    )
    return view_container
