"""无敌 AI — 技能管理页面（绝对定位栅格 + 编辑模式拖拽 + 悬浮简介）

直接复用「任务」页的栅格引擎（grid_engine.py），不再另写一套平行代码：
- 栅格几何（列宽浮点等分、网格线）、编辑模式拖拽格子、尺寸调整弹窗，全部来自 grid_engine
- 平时（非编辑模式）小卡片只显示「名称 + 启用/停用状态药丸」，文件名、参数、简介
  都收进鼠标悬浮时弹出的小框（tooltip）里，避免挤爆 1×1 小卡片
- 「编辑布局」下才显示 🗑️ 删除 / ⤢ 调整尺寸 图标按钮，并支持拖拽移动
- 卡片默认尺寸 1×1（重新布局后自动严丝合缝铺满 8 列）
- ✅ 启用/禁用状态药丸（绿=启用/灰=停用，点一下翻转）、⤢ 调整尺寸、🗑️ 删除、🔍 顶部搜索实时筛选
- ➕ 新建技能、📥 导入技能 弹窗

这样「任务」网格有的核心能力（拖拽定位 / 卡片尺寸编辑 / 悬浮简介 / 搜索）技能网格都直接复用同一份实现。
"""

import flet as ft
import json
import os
import sys
import py_compile
import shutil
import theme
import database
import grid_engine
from skill_registry import get_registry
from components.modal import show_modal, show_snack as _modal_show_snack
from utils.app_launcher import launch_translator_ball, is_translator_running, stop_translator_ball

# ===== 复用 grid_engine 的栅格常量（与 history 完全一致）=====
NUM_COLS = grid_engine.NUM_COLS
ROW_H = grid_engine.ROW_H
GAP = grid_engine.GAP
GRID_LINE = grid_engine.GRID_LINE
DRAG_GROUP = "skills_grid"  # Draggable / DragTarget 分组名
DEFAULT_COL_W = grid_engine.DEFAULT_COL_W
SKILL_W = 1            # 技能卡片默认占 1 列宽
SKILL_H = 1            # 技能卡片默认占 1 行高

# 顶行预留给「应用」（译球），普通技能一律从第 1 行开始往下排
RESERVED_ROWS = 1

# skills 目录：开发模式下是项目根的 skills/，打包后在 BUNDLE_DIR 下
if getattr(sys, "frozen", False):
    SKILLS_DIR = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), "skills")
else:
    SKILLS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills")

# 新建技能的代码模板
_SKILL_TEMPLATE = '''skill_info = {{
    "name": "{display_name}",
    "description": "{description}",
    "version": "1.0.0",
}}

def run(query):
    """技能主函数：接收参数，返回文本结果。

    参数名自行修改（如改为 file_path、content 等），
    参数会自动注入到 AI 的 Function Calling 工具列表。
    """
    # 在这里写你的技能逻辑
    result = f"你输入了：{{query}}"
    return result
'''


# ===== 位置 + 尺寸持久化（编辑拖拽 / 尺寸调整后存这里：name -> [col,row,w,h]）=====
def _get_positions():
    try:
        v = json.loads(database.get_setting("skill_grid", "{}"))
        if isinstance(v, dict):
            return v
    except (json.JSONDecodeError, TypeError):
        pass
    return {}


def _set_positions(d):
    database.set_setting("skill_grid", json.dumps(d))


# 译球（应用）专属布局：只存尺寸 [w,h]，位置固定 (0,0) 不存。
# 与普通技能分开存，因为译球并非技能、不在 skill_registry 里。
def _get_app_size():
    try:
        v = json.loads(database.get_setting("translator_grid", ""))
        if isinstance(v, (list, tuple)) and len(v) >= 2:
            w = max(1, int(v[0] or 1))
            h = max(1, int(v[1] or 1))
            return min(w, NUM_COLS), h
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return 1, 1  # 默认 1 列 × 1 行（应用卡片默认小卡）


def _set_app_size(w, h):
    database.set_setting("translator_grid", json.dumps([w, h]))


# 译球卡片是否显示：默认显示；隐藏后可在「应用」行点「添加」恢复（只是不渲染卡片，并非删除应用）
def _get_app_visible():
    return database.get_setting("translator_hidden", "") != "1"


def _set_app_visible(visible):
    database.set_setting("translator_hidden", "" if visible else "1")


def build_skills_view(page: ft.Page, sidebar=None):
    """构建技能管理页面（绝对定位栅格 + 编辑模式 + 尺寸编辑，复用 grid_engine）"""
    keyword_box = [""]
    edit_mode = [False]   # 是否处于「编辑布局」模式

    sidebar_container = sidebar.container if sidebar is not None else None

    # 最外层视图容器占位：build_grid() 里要读它的渲染宽度（真实内容区宽）。
    # 必须先初始化为 None，否则首次 build_grid() 在下方赋值前调用时，
    # 闭包引用 view_container 会因「外层局部变量尚未赋值」而抛
    # "free variable 'view_container' referenced before assignment in enclosing scope"。
    view_container = None
    # 「应用」行右侧：提示文字 / 「添加译球」入口（译球隐藏时才显示）
    app_add_btn = None
    app_hint = None

    # 把「侧边栏折叠/展开」接上：切换后自动重排栅格
    # 注：history.py 已把自己对 sidebar._on_toggle 的包装存到 sidebar._history_wrapped，
    # 且其包装内改为转发到动态属性 page._history_build_grid（见下方 main 改写约定），
    # 因此技能页只需保证 page._history_build_grid 指向自己的 build_grid 即可被连带重排。
    # 若 history 页尚未初始化该包装（用户先访问技能页），这里补一个等价包装。
    if sidebar is not None and not getattr(sidebar, "_skills_wrapped", False):
        _orig = sidebar._on_toggle

        def _wrapped(e):
            _orig(e)
            try:
                g = getattr(page, "_history_build_grid", None)
                if g is not None:
                    page.run_task(g)
            except Exception:
                pass

        sidebar._on_toggle = _wrapped
        sidebar._skills_wrapped = True

    # 动态尺寸（build_grid 每次重算，让 8 列恰好等分可用宽度）
    dims = {
        "col_w": DEFAULT_COL_W,
        "cell_w": DEFAULT_COL_W + GAP,
        "cell_h": ROW_H + GAP,
    }

    # 一次性迁移：把旧版默认 2×2 的卡片布局重置为 1×1 新默认（仅首次执行，
    # 之后用户手动拖拽/调整的尺寸与位置都正常保留，不会再次被清）。
    if database.get_setting("skill_grid_migrated_v1", "") != "1":
        try:
            database.set_setting("skill_grid", "{}")
        except Exception:
            pass
        database.set_setting("skill_grid_migrated_v1", "1")

    # 一次性迁移：译球应用卡旧默认 2×1 → 新默认 1×1（仅首次执行，
    # 之后以用户手动调整的尺寸为准，不会再次被清）。
    if database.get_setting("translator_grid_migrated_v1", "") != "1":
        try:
            database.set_setting("translator_grid", "")  # 清空 → _get_app_size 回退到 1×1
        except Exception:
            pass
        database.set_setting("translator_grid_migrated_v1", "1")

    # ===== 读取技能（按关键词过滤，按名称排序）=====
    def load_skills():
        try:
            registry = get_registry()
            if not registry._loaded:
                registry.load_all()
        except Exception:
            registry = None
        if not registry:
            return []
        kw = keyword_box[0].strip().lower()
        items = []
        for name, sk in registry._skills.items():
            info = sk.get("info", {})
            disp = info.get("name", name)
            desc = info.get("description", "")
            if kw and kw not in name.lower() and kw not in disp.lower() and kw not in desc.lower():
                continue
            items.append((name, sk))
        items.sort(key=lambda x: x[0])  # 名称稳定排序，位置解析只负责 (col,row,w,h)
        return items

    # ===== 解析每个技能的位置 + 尺寸（已存取的用存的，未存的按默认 2×2 自动排到空位）=====
    def resolve_positions(items):
        """把技能映射到互不重叠的栅格位置，返回 {name: (col,row,w,h)}。

        两遍布局，确保任何情况下卡片都不会互相遮挡（此前调整尺寸放大后，
        新尺寸会盖住相邻卡片，看起来像「卡片直接消失」）：
        - 第一遍：saved 位置合法【且不与已放置卡片重叠】者，按 saved 原位放置；
        - 第二遍：其余（无 saved / 非法 / 与他人重叠）者，自动找最靠前的空位让开。

        注意：顶端 RESERVED_ROWS 行被「应用」（译球）占用，普通技能一律从
        第 RESERVED_ROWS 行（即第 1 行）开始往下排，不能占用顶行。
        """
        saved = _get_positions()
        app_w, app_h = _get_app_size()
        result = {}
        used = []
        # 顶行「应用」(译球) 固定占用 (0,0,app_w,app_h)，普通技能必须避开该区域；
        # 译球被隐藏时不占区域，普通技能自行占据顶行。
        if _get_app_visible():
            used.append((0, 0, app_w, app_h))
        pending = []    # 待自动排布的 (name, w, h)（保留其想要的尺寸）

        def _overlaps(c, r, w, h):
            return any(
                not (c + w <= uc or uc + uw <= c
                      or r + h <= ur or ur + uh <= r)
                for (uc, ur, uw, uh) in used
            )

        # 第一遍：按 saved 放置（合法、不重叠、且不在预留顶行内者）
        for name, _ in items:
            p = saved.get(name)
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                c, r = int(p[0] or 0), int(p[1] or 0)
                w = int(p[2]) if len(p) > 2 and p[2] else SKILL_W
                h = int(p[3]) if len(p) > 3 and p[3] else SKILL_H
                legal = (0 <= c <= NUM_COLS - w and r >= RESERVED_ROWS and w >= 1 and h >= 1)
                if legal and not _overlaps(c, r, w, h):
                    result[name] = (c, r, w, h)
                    used.append((c, r, w, h))
                    continue
                pending.append((name, w, h))   # 非法/重叠/在预留行内：保留尺寸，留到第二遍
            else:
                pending.append((name, SKILL_W, SKILL_H))  # 旧格式/缺失：用默认尺寸

        # 第二遍：自动找不重叠空位（从预留行之下开始搜索）。
        # 搜索行上界取「当前所有卡片的最底部 + 本卡高度」，保证一定能找到空位。
        for name, w, h in pending:
            placed = False
            bottom = max((ur + uh for _, ur, _, uh in used), default=0)
            for r in range(RESERVED_ROWS, bottom + h + 1):
                for c in range(0, NUM_COLS - w + 1):
                    if not _overlaps(c, r, w, h):
                        result[name] = (c, r, w, h)
                        used.append((c, r, w, h))
                        placed = True
                        break
                if placed:
                    break
            if not placed:  # 理论兜底：叠到最底部下方（按卡片底部计算，避免重叠）
                r = max((ur + uh for _, ur, _, uh in used), default=0)
                result[name] = (0, r, w, h)
                used.append((0, r, w, h))
        return result

    # ===== 禁用列表（复用 database 公共函数）=====
    def _get_disabled():
        return database.get_disabled_skills()

    def _set_disabled(disabled_set):
        database.set_disabled_skills(disabled_set)

    def show_snack(text, color=None):
        _modal_show_snack(page, text, color)

    # ===== 单张技能卡片（绝对定位；编辑模式下由外层 Draggable 拖拽）=====
    def build_card(name, skill, w, h):
        info = skill.get("info", {})
        params = skill.get("params", {})
        properties = params.get("properties", {})
        required = params.get("required", [])

        # 参数摘要（放进悬浮框，不再直接显示在卡片上）
        if not properties:
            param_text = "无参数"
        else:
            parts = []
            for pname, pinfo in properties.items():
                ptype = pinfo.get("type", "string")
                tag = "必填" if pname in required else "可选"
                parts.append(f"{pname}({ptype},{tag})")
            param_text = "、".join(parts)

        is_disabled = name in _get_disabled()

        col_w = dims["col_w"]
        card_w = w * col_w + (w - 1) * GAP
        card_h = h * ROW_H + (h - 1) * GAP
        narrow = card_w < 110

        description = info.get("description", "（无描述）")
        disp_name = info.get("name", name)
        enabled = not is_disabled   # 当前是否启用（整卡灰掉与否都看它）

        # 启用/停用：紧凑「状态药丸」——一眼看出当前状态，点一下翻转。
        # 启用=绿底绿字 + 绿点；停用=灰底灰字 + 灰点。占地小、状态清楚、好点。
        toggle = ft.Container(
            content=ft.Row([
                ft.Container(
                    width=7, height=7, border_radius=3.5,
                    bgcolor=ft.Colors.GREEN_600 if not is_disabled else ft.Colors.GREY_600,
                ),
                ft.Text(
                    "已启用" if not is_disabled else "已停用",
                    size=10, weight=ft.FontWeight.W_500,
                    color=ft.Colors.GREEN_900 if not is_disabled else ft.Colors.GREY_800,
                ),
            ], spacing=4, alignment=ft.MainAxisAlignment.CENTER, height=14),
            padding=ft.Padding(7, 3, 7, 3),
            border_radius=10,
            bgcolor=ft.Colors.GREEN_100 if not is_disabled else ft.Colors.GREY_300,
            ink=True,
            tooltip="点击切换 启用 / 停用",
            on_click=lambda e, sn=name, dis=is_disabled: _on_toggle(sn, dis),
        )

        # 删除 / 调整尺寸 图标按钮：仅在「编辑布局」模式下显示，
        # 平时卡片只留「名字 + 小启用按钮」，避免小卡片被塞爆。
        edit_icons = []
        if edit_mode[0]:
            del_btn = grid_engine.make_icon(
                "🗑️", lambda e, sn=name: _confirm_delete(sn), "删除技能", danger=True, narrow=narrow)
            resize_btn = grid_engine.make_icon(
                "⤢", lambda e, sn=name, cw=w, ch=h: _show_resize_modal(sn, cw, ch),
                "调整卡片尺寸", narrow=narrow)
            edit_icons = [del_btn, resize_btn]

        # 悬浮框：展示文件名、参数、简介（平时不在卡片上显示，鼠标悬停才出现）
        tip_lines = [
            f"⚡ {disp_name}",
            f"文件名：{name}.py",
            f"参数：{param_text}",
        ]
        if description and description != "（无描述）":
            tip_lines.append(f"简介：{description}")
        tooltip = "\n".join(tip_lines)

        content = ft.Container(
            content=ft.Column([
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Text("⚡", size=15,
                                   color=ft.Colors.GREY_400 if not enabled else theme.TEXT_PRIMARY),
                            ft.Container(
                                content=ft.Text(disp_name, size=13,
                                             weight=ft.FontWeight.W_500,
                                             color=ft.Colors.GREY_500 if not enabled else theme.TEXT_PRIMARY,
                                             max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                expand=True,
                            ),
                        ] + edit_icons,
                        spacing=4, vertical_alignment=ft.CrossAxisAlignment.START),
                    expand=True,
                ),
                ft.Container(height=6),
                toggle,
            ], spacing=0),
            width=card_w, height=card_h, padding=12,
            bgcolor=ft.Colors.GREY_100 if not enabled else theme.BG_CARD,
            border=ft.Border.all(1, ft.Colors.GREY_300 if not enabled else theme.DIVIDER_COLOR),
            border_radius=theme.CARD_RADIUS,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,  # 内容溢出裁掉，不压到下方卡片
            tooltip=tooltip,
        )
        return content

    # ===== 编辑模式：一个可投放的栅格格子（DragTarget，复用 grid_engine）=====
    def make_drop_cell(c, r):
        # 放下时：读该技能当前宽高做右侧越界钳制 → 写库 → 只移动单卡定位 Container
        def on_acc(cc, rr, sname):
            pos = _get_positions()
            p = pos.get(sname, [cc, rr, SKILL_W, SKILL_H])
            w = int(p[2]) if len(p) > 2 and p[2] else SKILL_W
            h = int(p[3]) if len(p) > 3 and p[3] else SKILL_H
            nc = max(0, min(cc, NUM_COLS - w))
            pos[sname] = [nc, rr, w, h]
            _set_positions(pos)
            cell = drag_cells.get(sname)
            if cell is not None:
                cell.left = nc * dims["cell_w"]
                cell.top = rr * dims["cell_h"]
                cell.update()
            show_snack("位置已更新", ft.Colors.GREEN_400)
        return grid_engine.make_drop_cell(
            page, c, r, dims["cell_w"], dims["cell_h"],
            DRAG_GROUP, grid_engine.CELL_HL, on_accept=on_acc)

    # ===== 译球（悬浮翻译）应用卡：固定在网格顶行，尺寸可调（默认 1×1）=====
    # 这是从旧「工作区」页迁过来的小应用，功能完全由 utils.app_launcher 提供。
    def build_app_card(card_w, card_h):
        """一张「译球」应用卡片，固定在网格第 0 行，尺寸可调（默认 1×1）。
        布局（竖向居中）：顶部=名字「译球」；中间=绿底白字「译」圆形图标；
        底部=设置/删除/缩放 按钮（仅编辑布局模式显示）。
        """
        def on_open(e):
            # 点击切换：在运行则关闭，未运行则启动
            if is_translator_running():
                stop_translator_ball(snack_fn=show_snack)
                build_grid()  # 重新构建，刷新「已在运行」状态
                show_snack("译球已关闭", ft.Colors.GREY_500)
                return
            launch_translator_ball(page=page, snack_fn=show_snack)
            build_grid()  # 重新构建，刷新「已在运行」状态
            show_snack("译球已启动，请在桌面右上角找到它", theme.MAIN_COLOR)

        def on_settings(e):
            show_translator_settings()

        def on_delete(e):
            _set_app_visible(False)
            _sync_app_header(False)
            build_grid()
            show_snack("译球已隐藏，可在「应用」行点「添加」恢复", ft.Colors.GREY_500)

        def on_resize(e):
            _show_resize_app()

        # 绿底白字「译」圆形图标
        icon_circle = ft.Container(
            content=ft.Text("译", size=20, color=ft.Colors.WHITE, weight=ft.FontWeight.BOLD),
            width=44, height=44, border_radius=22,
            bgcolor=theme.MAIN_COLOR, alignment=ft.Alignment(0, 0),
        )

        # 名字（顶部居中）+ 图标（中间）构成点击区，点击切换开/关译球；
        # 底部按钮区独立，点击按钮不会误触发打开。
        running = is_translator_running()
        name_txt = ft.Text("译球", size=13, weight=ft.FontWeight.W_500,
                           color=theme.TEXT_PRIMARY, text_align=ft.TextAlign.CENTER)
        click_col = [name_txt, icon_circle]
        if running:
            click_col.append(ft.Text("● 运行中", size=10, color=theme.MAIN_COLOR,
                                     text_align=ft.TextAlign.CENTER))
        click_area = ft.Container(
            content=ft.Column(click_col, spacing=6,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              alignment=ft.MainAxisAlignment.CENTER, expand=True),
            on_click=on_open, expand=True,
            tooltip="点击关闭译球" if running else "点击打开译球",
        )

        # 底部按钮组（仅编辑布局模式显示：设置 / 删除(隐藏) / 缩放）
        edit_btns = []
        if edit_mode[0]:
            narrow = card_w < 90
            settings_btn = grid_engine.make_icon("⚙", on_settings, "译球设置", narrow=narrow)
            del_btn = grid_engine.make_icon("🗑️", on_delete, "隐藏译球", danger=True, narrow=narrow)
            resize_btn = grid_engine.make_icon("⤢", on_resize, "调整译球卡片尺寸", narrow=narrow)
            edit_btns = [settings_btn, del_btn, resize_btn]
        btn_row = ft.Row(edit_btns, spacing=6, alignment=ft.MainAxisAlignment.CENTER)

        return ft.Container(
            content=ft.Column([click_area, btn_row], spacing=6,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              expand=True),
            padding=10, border_radius=theme.CARD_RADIUS,
            bgcolor=theme.BG_CARD,
            shadow=ft.BoxShadow(blur_radius=4, color="#20000000"),
            width=card_w, height=card_h,
        )

    def show_translator_settings(e=None):
        """译球自己的设置弹窗：API 可独立配置，留空则复用无敌『模型设置』。"""
        t_api_url = database.get_setting("translator_api_url", "") or ""
        t_api_key = database.get_setting("translator_api_key", "") or ""
        t_model = database.get_setting("translator_model", "") or ""
        t_vision = database.get_setting("translator_vision_model", "") or ""
        t_mode = (database.get_setting("translator_mode", "ocr") or "ocr").strip() or "ocr"
        t_mock = (database.get_setting("translator_mock", "true") or "true") == "true"

        api_url_f = ft.TextField(label="API 地址", value=t_api_url, border_radius=8, width=440,
                                 hint_text="留空则复用『模型设置』中的 API 地址")
        api_key_f = ft.TextField(label="API Key（密钥）", value=t_api_key, border_radius=8, width=440,
                                 password=True, can_reveal_password=True,
                                 hint_text="留空则复用『模型设置』中的 Key")
        model_f = ft.TextField(label="翻译模型（OCR 文本翻译用）", value=t_model, border_radius=8, width=440,
                               hint_text="留空用默认（deepseek-chat）")
        vision_f = ft.TextField(label="视觉模型（截图看图用）", value=t_vision, border_radius=8, width=440,
                                hint_text="如 deepseek-v4-flash / deepseek-v4-pro；留空用默认")
        mode_dd = ft.Dropdown(label="翻译模式", value=t_mode, width=440, border_radius=8, options=[
            ft.dropdown.Option(key="ocr", text="OCR 本地识别 + 翻译（默认，立即可用）"),
            ft.dropdown.Option(key="vision", text="视觉模型看图翻译（需视觉模型 API）"),
        ])
        mock_sw = ft.Switch(value=t_mock, active_color=theme.MAIN_COLOR)

        api_url_f.on_change = lambda e: database.set_setting("translator_api_url", e.control.value or "")
        api_key_f.on_change = lambda e: database.set_setting("translator_api_key", e.control.value or "")
        model_f.on_change = lambda e: database.set_setting("translator_model", e.control.value or "")
        vision_f.on_change = lambda e: database.set_setting("translator_vision_model", e.control.value or "")
        mode_dd.on_change = lambda e: database.set_setting("translator_mode", e.control.value)
        mock_sw.on_change = lambda e: database.set_setting("translator_mock", str(e.control.value).lower())

        body = [
            ft.Text("译球（悬浮翻译）· 独立设置", size=16, weight=ft.FontWeight.W_500, color=theme.TEXT_PRIMARY),
            ft.Container(height=6),
            ft.Text("译球的 API 可单独配置；各项留空时自动复用『无敌设置 → 模型设置』里的地址与 Key。",
                     size=12, color=theme.TEXT_SECONDARY),
            ft.Container(height=14),
            api_url_f,
            ft.Container(height=10),
            api_key_f,
            ft.Container(height=10),
            model_f,
            ft.Container(height=10),
            vision_f,
            ft.Container(height=10),
            mode_dd,
            ft.Container(height=12),
            ft.Row([mock_sw, ft.Text("演示模式（开 = 不调接口，用假数据验证外观）",
                                      size=12, color=theme.TEXT_SECONDARY)],
                   spacing=8),
        ]

        def on_launch(e):
            launch_translator_ball(page=page, snack_fn=show_snack)
            build_grid()  # 刷新「已在运行」状态
            show_snack("译球已启动", theme.MAIN_COLOR)

        def on_close_app(e):
            stop_translator_ball(snack_fn=show_snack)
            build_grid()  # 刷新「已在运行」状态
            show_snack("译球已关闭", ft.Colors.GREY_500)

        show_modal(
            page, width=480, body=body,
            actions=[
                ("启动译球", on_launch, ft.ButtonStyle(bgcolor=theme.MAIN_COLOR, color=ft.Colors.WHITE)),
                ("关闭译球", on_close_app),
                ("关闭", None),
            ],
        )

    # ===== 栅格主体（Stack 绝对定位；底层网格线 + [编辑]投放格 + 卡片）=====
    grid_stack = ft.Stack()
    drag_cells = {}  # 编辑模式：技能名 → 定位 Container 映射，拖拽后只移动单卡

    def build_grid():
        grid_stack.controls.clear()
        drag_cells.clear()
        skills = load_skills()

        # ---- 可用宽度（优先真实内容区，其次窗口估算）----
        pad_w = 80  # view_container 左右 padding 各 40
        sidebar_w = theme.SIDEBAR_WIDTH
        if sidebar_container is not None:
            try:
                sw = int(getattr(sidebar_container, "width", 0) or 0)
                if sw > 0:
                    sidebar_w = sw
            except Exception:
                pass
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

        # 列宽浮点精确等分，横向严丝合缝铺满 avail_w（复用 grid_engine）
        col_w, cell_w, cell_h, content_w = grid_engine.compute_dims(avail_w, NUM_COLS, GAP, ROW_H)
        dims["col_w"] = col_w
        dims["cell_w"] = cell_w
        dims["cell_h"] = cell_h

        # 译球应用卡尺寸：从译球专属布局读取（默认 1×1），固定在第 0 行
        app_w, app_h = _get_app_size()
        app_visible = _get_app_visible()
        app_card_w = app_w * col_w + (app_w - 1) * GAP
        app_card_h = app_h * ROW_H + (app_h - 1) * GAP

        # 没有普通技能时的提示（译球仍照常显示，故不在此提前 return）
        no_skill_hint = None
        if not skills:
            hint = "没有匹配的技能" if keyword_box[0] else "还没有技能，点右上角「➕ 新建技能」或「📥 导入技能」"
            no_skill_hint = ft.Container(
                content=ft.Text(hint, size=14, color=theme.TEXT_SECONDARY),
                left=0, top=app_h * cell_h + 16,
            )

        positions = resolve_positions(skills) if skills else {}
        # 顶行被译球占用 app_h 行；译球隐藏时从第 0 行起算
        max_row = app_h if app_visible else 0
        for (_, r, w, h) in positions.values():
            max_row = max(max_row, r + h)
        grid_rows = max(6, max_row + (3 if edit_mode[0] else 1))

        content_h = grid_rows * cell_h

        # 1) 底层网格线（复用 grid_engine）
        grid_engine.draw_grid_lines(
            grid_stack, grid_rows, cell_w, cell_h, content_w, content_h, NUM_COLS, GRID_LINE)

        # 2) 编辑模式：铺满可投放格子（跳过预留给「应用」的顶行）
        if edit_mode[0]:
            for r in range(grid_rows):
                for c in range(NUM_COLS):
                    # 译球占用的左上矩形区域 (0..app_w-1, 0..app_h-1) 不铺投放格，
                    # 普通技能拖不进译球占据的空间（译球隐藏时整片可投放）
                    if app_visible and r < app_h and c < app_w:
                        continue
                    grid_stack.controls.append(make_drop_cell(c, r))

        # 3) 译球应用卡：固定在第 0 行第 0 列（已被隐藏则不渲染）
        if app_visible:
            app_card = build_app_card(app_card_w, app_card_h)
            grid_stack.controls.append(ft.Container(left=0, top=0, content=app_card))

        # 4) 普通技能卡片：按 col/row 绝对定位，浮在最上层（均在第 1 行及以后）
        for (name, skill) in skills:
            col, row, w, h = positions.get(name, (0, RESERVED_ROWS, SKILL_W, SKILL_H))
            card = build_card(name, skill, w, h)
            left = col * cell_w
            top = row * cell_h
            if edit_mode[0]:
                drag = ft.Draggable(group=DRAG_GROUP, content=card, data=name)
                cell = ft.Container(left=left, top=top, content=drag)
                grid_stack.controls.append(cell)
                drag_cells[name] = cell
            else:
                grid_stack.controls.append(ft.Container(left=left, top=top, content=card))

        if no_skill_hint is not None:
            grid_stack.controls.append(no_skill_hint)

        grid_stack.width = content_w
        grid_stack.height = content_h
        page.update()

    # ===== 窗口缩放重排：复用 history 的全局包装器机制 =====
    # history 页首次进入时会安装 page.on_resize 包装器（guard: page._history_resize_wrapped），
    # 该包装器转发调用 page._history_build_grid。技能页只需把 build_grid 登记到该属性，
    # 即可随窗口缩放自动重排；离开技能页由 main.switch_page 把该属性置 None。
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

    # ===== 切换启用/禁用 =====
    def _on_toggle(skill_name, enabled):
        disabled = _get_disabled()
        if enabled:
            disabled.discard(skill_name)
        else:
            disabled.add(skill_name)
        _set_disabled(disabled)
        show_snack(
            f"技能 [{skill_name}] 已{'启用' if enabled else '禁用'}",
            ft.Colors.GREEN_400 if enabled else ft.Colors.ORANGE_600,
        )
        build_grid()  # 立即刷新卡片，让「启用/停用」按钮文字同步

    # ===== 尺寸调整（⤢ 按钮 → 弹窗输入列×行，复用 grid_engine.show_resize_modal）=====
    def _show_resize_modal(sname, cw, ch):
        def on_save(nw, nh):
            pos = _get_positions()
            # 保留原 col/row（尺寸变了也不挪位置）；右侧越界则左移
            old = pos.get(sname, [0, 0, cw, ch])
            oc, orr = int(old[0] or 0), int(old[1] or 0)
            nc = max(0, min(oc, NUM_COLS - nw))
            pos[sname] = [nc, orr, nw, nh]
            # 把被放大后新尺寸压到的其它卡片位置清掉，让它们在重排时自动让开，
            # 否则新卡片会盖住相邻卡片，看起来像「卡片直接消失」。
            for other, p in list(pos.items()):
                if other == sname or not (isinstance(p, (list, tuple)) and len(p) >= 2):
                    continue
                oc2, or2 = int(p[0] or 0), int(p[1] or 0)
                ow2 = int(p[2]) if len(p) > 2 and p[2] else SKILL_W
                oh2 = int(p[3]) if len(p) > 3 and p[3] else SKILL_H
                overlap = not (nc + nw <= oc2 or oc2 + ow2 <= nc
                               or orr + nh <= or2 or or2 + oh2 <= orr)
                if overlap:
                    del pos[other]   # 删除其位置 → resolve_positions 第二遍自动找新空位
            _set_positions(pos)
            build_grid()
            show_snack(f"尺寸已调整为 {nw}×{nh}", ft.Colors.GREEN_400)
        grid_engine.show_resize_modal(page, "调整卡片尺寸", cw, ch, NUM_COLS, on_save=on_save)

    # ===== 译球应用卡尺寸调整（位置固定 (0,0)，仅改尺寸）=====
    def _show_resize_app(e=None):
        w, h = _get_app_size()

        def on_save(nw, nh):
            # 列数 1..NUM_COLS，行数 1..6（防占满）
            nw = min(max(nw, 1), NUM_COLS)
            nh = max(1, min(nh, 6))
            _set_app_size(nw, nh)
            build_grid()  # 重新构建，刷新顶行译球卡的尺寸
            show_snack(f"译球卡片尺寸已调整为 {nw}×{nh}", ft.Colors.GREEN_400)

        grid_engine.show_resize_modal(page, "调整译球卡片尺寸", w, h, NUM_COLS, on_save=on_save)

    # ===== 删除确认 =====
    def _confirm_delete(skill_name):
        def do_delete(e):
            file_path = os.path.join(SKILLS_DIR, f"{skill_name}.py")
            deleted = False
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                    deleted = True
                except Exception as ex:
                    show_snack(f"删除文件失败：{str(ex)[:60]}", ft.Colors.RED_400)
                    return
            try:
                registry = get_registry()
                if skill_name in registry._skills:
                    del registry._skills[skill_name]
            except Exception:
                pass
            disabled = _get_disabled()
            disabled.discard(skill_name)
            _set_disabled(disabled)
            pos = _get_positions()
            if skill_name in pos:
                del pos[skill_name]
                _set_positions(pos)
            build_grid()
            if deleted:
                show_snack(f"技能 [{skill_name}] 已删除", ft.Colors.GREEN_400)

        show_modal(
            page, title=f"确认删除技能 [{skill_name}]？",
            body=ft.Text("删除后不可恢复，该技能将不再可用。", size=13, color=theme.TEXT_SECONDARY),
            actions=[("取消", None), ("删除", do_delete, ft.ButtonStyle(color=ft.Colors.RED_400))],
        )

    # ===== 新建技能弹窗 =====
    def show_create_modal(e=None):
        name_field = ft.TextField(
            label="技能文件名（英文，如 my_skill）",
            width=440, height=45,
            border_color=theme.MAIN_COLOR,
            hint_text="将生成 skills/此名称.py",
        )
        display_name_field = ft.TextField(
            label="技能显示名（中文）",
            width=440, height=45,
            border_color=theme.MAIN_COLOR,
            hint_text="如：查询天气",
        )
        desc_field = ft.TextField(
            label="技能描述",
            width=440, height=45,
            border_color=theme.MAIN_COLOR,
            hint_text="AI 会根据这段描述决定何时调用此技能",
        )
        code_field = ft.TextField(
            label="代码（Python）",
            multiline=True, min_lines=10, max_lines=20,
            width=440,
            border_color=theme.MAIN_COLOR,
            text_size=12,
        )

        def on_name_change(e):
            dn = display_name_field.value or "新技能"
            desc = desc_field.value or "技能描述"
            if name_field.value and name_field.value.strip():
                code_field.value = _SKILL_TEMPLATE.format(
                    display_name=dn,
                    description=desc,
                )
                page.update()

        name_field.on_change = on_name_change
        desc_field.on_change = on_name_change

        def do_save(e):
            fname = (name_field.value or "").strip()
            if not fname:
                show_snack("请填写技能文件名", ft.Colors.ORANGE_600)
                return False
            if not fname.replace("_", "").isalnum():
                show_snack("文件名只能用英文字母、数字和下划线", ft.Colors.ORANGE_600)
                return False
            code = code_field.value or ""
            if not code.strip():
                show_snack("请填写代码", ft.Colors.ORANGE_600)
                return False

            file_path = os.path.join(SKILLS_DIR, f"{fname}.py")
            if os.path.exists(file_path):
                show_snack(f"技能 [{fname}] 已存在，请换名字", ft.Colors.ORANGE_600)
                return False

            os.makedirs(SKILLS_DIR, exist_ok=True)
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(code)
            except Exception as ex:
                show_snack(f"写入文件失败：{str(ex)[:60]}", ft.Colors.RED_400)
                return False

            try:
                py_compile.compile(file_path, doraise=True)
            except py_compile.PyCompileError as ex:
                os.remove(file_path)
                show_snack(f"代码语法错误：{str(ex)[:80]}", ft.Colors.RED_400, duration=4000)
                return False

            try:
                import importlib
                if fname not in sys.path:
                    sys.path.insert(0, SKILLS_DIR)
                mod = importlib.import_module(fname)
                if not hasattr(mod, "skill_info") or not hasattr(mod, "run"):
                    os.remove(file_path)
                    show_snack("代码缺少 skill_info 或 run 函数", ft.Colors.RED_400)
                    return False
            except Exception as ex:
                import logger
                logger.get_logger().warning(f"新技能 [{fname}] 导入失败（可能缺少依赖）: {ex}")

            try:
                registry = get_registry()
                registry._load_one(fname)
            except Exception:
                pass

            build_grid()
            show_snack(f"技能 [{fname}] 创建成功！", ft.Colors.GREEN_400)

        show_modal(
            page, title="新建技能",
            body=[
                name_field,
                ft.Container(height=4),
                display_name_field,
                ft.Container(height=4),
                desc_field,
                ft.Container(height=8),
                code_field,
            ],
            actions=[("取消", None), ("保存", do_save, ft.ButtonStyle(color=ft.Colors.GREEN_400))],
            width=480,
        )

    # ===== 导入技能 =====
    def show_import_modal(e=None):
        try:
            from utils.tk_dialogs import tk_select_file
            src_path = tk_select_file(
                title="选择技能文件（.py）",
                filetypes=[("Python 文件", "*.py")],
            )
        except Exception:
            show_snack("无法打开文件选择器", ft.Colors.RED_400)
            return

        if not src_path:
            return

        fname = os.path.splitext(os.path.basename(src_path))[0]
        if not fname.replace("_", "").isalnum():
            show_snack("文件名只能用英文字母、数字和下划线", ft.Colors.ORANGE_600)
            return

        dest_path = os.path.join(SKILLS_DIR, f"{fname}.py")
        if os.path.exists(dest_path):
            show_snack(f"技能 [{fname}] 已存在", ft.Colors.ORANGE_600)
            return

        try:
            py_compile.compile(src_path, doraise=True)
        except py_compile.PyCompileError as ex:
            show_snack(f"文件语法错误：{str(ex)[:60]}", ft.Colors.RED_400)
            return

        try:
            os.makedirs(SKILLS_DIR, exist_ok=True)
            shutil.copy2(src_path, dest_path)
        except Exception as ex:
            show_snack(f"复制文件失败：{str(ex)[:60]}", ft.Colors.RED_400)
            return

        try:
            import importlib
            if fname not in sys.path:
                sys.path.insert(0, SKILLS_DIR)
            mod = importlib.import_module(fname)
            if not hasattr(mod, "skill_info") or not hasattr(mod, "run"):
                os.remove(dest_path)
                show_snack("文件缺少 skill_info 或 run 函数", ft.Colors.RED_400)
                return
        except Exception as ex:
            import logger
            logger.get_logger().warning(f"导入技能 [{fname}] 加载失败（可能缺少依赖）: {ex}")
        try:
            registry = get_registry()
            registry._load_one(fname)
        except Exception:
            pass

        build_grid()
        show_snack(f"技能 [{fname}] 导入成功！", ft.Colors.GREEN_400)

    # ===== 搜索 =====
    def on_search(e):
        keyword_box[0] = (search_box.value or "").strip()
        build_grid()

    search_box = ft.TextField(
        hint_text="🔍 搜索技能…", width=260, height=40,
        on_change=on_search, border_radius=20,
        content_padding=ft.Padding(12, 0, 12, 0),
    )

    # ===== 编辑模式开关 =====
    edit_btn_text = ft.Text("✏️ 编辑布局", size=13, color=theme.TEXT_PRIMARY)
    edit_btn = ft.Container(
        content=edit_btn_text, ink=True, padding=ft.Padding(12, 8, 12, 8),
        border_radius=18, bgcolor=theme.BG_SIDEBAR,
    )
    edit_hint = ft.Text("拖拽卡片可改变位置，完成后点「✅ 完成」；⤢ 可调整卡片大小", size=12,
                        color=theme.MAIN_COLOR, visible=False)

    def toggle_edit(e=None):
        edit_mode[0] = not edit_mode[0]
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

    edit_btn.on_click = toggle_edit

    # 顶部按钮
    create_btn = ft.Container(
        content=ft.Text("➕ 新建技能", size=13, color=ft.Colors.WHITE),
        padding=ft.Padding(16, 8, 16, 8), border_radius=18,
        bgcolor=theme.MAIN_COLOR, ink=True, on_click=show_create_modal,
    )
    import_btn = ft.Container(
        content=ft.Text("📥 导入技能", size=13, color=theme.TEXT_PRIMARY),
        padding=ft.Padding(16, 8, 16, 8), border_radius=18,
        bgcolor=theme.BG_CARD,
        border=ft.Border.all(1, theme.DIVIDER_COLOR),
        ink=True, on_click=show_import_modal,
    )

    # 「应用」行右侧控件：提示文字 + 「添加译球」入口（隐藏时显示）
    app_hint = ft.Text("点击卡片即可打开译球", size=12, color=theme.TEXT_SECONDARY)
    app_add_btn = ft.Container(
        content=ft.Text("➕ 添加译球", size=12, color=theme.MAIN_COLOR),
        padding=ft.Padding(10, 5, 10, 5), border_radius=14,
        bgcolor=theme.BG_CARD, border=ft.Border.all(1, theme.DIVIDER_COLOR),
        ink=True, tooltip="把译球卡片加回技能页",
        on_click=lambda e: (_set_app_visible(True), _sync_app_header(True), build_grid()),
        visible=(database.get_setting("translator_hidden", "") == "1"),
    )

    def _sync_app_header(visible):
        """同步「应用」行：译球显示时显提示、隐藏时显「添加」入口。"""
        try:
            app_add_btn.visible = not visible
            app_hint.visible = visible
        except Exception:
            pass

    # 初始化 registry
    try:
        registry = get_registry()
        if not registry._loaded:
            registry.load_all()
    except Exception:
        pass

    # 首次构建栅格
    build_grid()

    # 首帧渲染后用最外层容器的真实宽度再算一次（修正构建期估算误差）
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
                ft.Text("⚡ 技能", size=24, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY),
                ft.Container(expand=True),
                import_btn,
                create_btn,
                edit_btn,
                search_box,
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=6),
            edit_hint,
            ft.Container(height=10),
            # 顶行网格的标注：这一行固定放「应用」（译球），普通技能从第 2 行往下
            ft.Row([
                ft.Text("🧩 应用", size=16, weight=ft.FontWeight.W_500, color=theme.TEXT_PRIMARY),
                ft.Container(expand=True),
                app_hint,
                app_add_btn,
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=10),
            ft.Container(expand=True, content=grid_scroll),
        ], expand=True, spacing=0),
        expand=True, bgcolor=theme.BG_WHITE, padding=ft.Padding(40, 40, 40, 40),
    )
    return view_container
