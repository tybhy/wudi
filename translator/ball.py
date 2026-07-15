"""翻译插件悬浮球（tkinter 无边框置顶圆球，常驻可见）。

行为（与其他软件常见悬浮球一致）：
  - 常驻桌面、置顶、无边框圆球，显示「译」字（配色沿用无敌主色 #00BFA5 青绿）
  - 鼠标悬停：变手型光标 + 圆变亮，提示可点击 / 拖动；离开恢复
  - 左键点击（未拖动）：触发 on_click 回调（弹出操作菜单）
  - 左键拖动：移动球位置（带边界钳制，不会把球拖出屏幕丢失）；松手若几乎没动则视为点击
  - 右键：弹出菜单（隐藏到托盘 / 退出）

注意：本控件不自己创建 Tk 根，必须挂在外部已存在的 Tk/Toplevel 之下（master=...），
      由外部统一 mainloop 驱动（与 TranslatorPanel 共享同一根，避免多 Tk 多 mainloop 冲突）。
"""

import sys
import tkinter as tk
import time as _time


class TranslatorBall:
    def __init__(self, master=None, on_click=None, on_exit=None, on_move=None,
                 on_hide=None, on_drop=None, on_settings=None, on_about=None,
                 on_text=None, size=54, edge_suspend=None):
        self.master = master
        self.on_click = on_click      # 左键点击（未拖动）回调
        self.on_exit = on_exit        # 右键菜单「退出」回调
        self.on_move = on_move        # 拖动球（位置变化）时回调，传最新 (x, y)
        self.on_hide = on_hide        # 右键菜单「隐藏到托盘」回调
        self.on_drop = on_drop        # 拖动结束（位置变化）时回调，传最终 (x, y)
        self.on_settings = on_settings  # 右键菜单「设置」回调
        self.on_about = on_about      # 右键菜单「关于」回调
        self.on_text = on_text        # 右键菜单「文本翻译」回调
        # 暂停吸边的判定回调：可调用、返回 True 时不自动收起。用于『翻译浮窗/设置/关于
        # 等卡片正开着』时——此时鼠标必然要离开球去操作卡片，若照旧 2 秒收起会打断操作。
        self.edge_suspend = edge_suspend
        self.size = size
        self.win = None
        self._cv = None
        self._drag = False
        self._moved = False
        self._offset_x = 0            # 按下时鼠标与窗口左上角的偏移（绝对定位用）
        self._offset_y = 0
        self._init_x = 0              # 按下时窗口位置（用于判断是否"真拖动"而非点击）
        self._init_y = 0
        self._last_move_ts = 0        # on_move 节流：上次回调时间戳
        self._oval_id = None          # 圆身画布项 id（悬停高亮用）
        self._menu = None
        # 吸边半隐藏（默认关闭，在设置里可开启）：开启后鼠标离开 2 秒自动收起到最近的
        # 屏幕边缘（只露一小截）。收起后保持在该位置，悬停只高亮、不弹回，拖动即从收起
        # 位置开始；不弹任何「已收起」提示（避免干扰）。
        self._edge_enabled = False
        self._edge = None             # 当前吸边方向 'l'/'r'/'t'/'b'/None（None=未收起）
        self._leave_timer = None

    # ---- 构建 ----------------------------------------------------------
    def build(self):
        if self.master is not None:
            win = tk.Toplevel(self.master)
        else:
            win = tk.Tk()
            win.withdraw()
        self.win = win
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.9)
        # 键色：用一个绝不会出现在球身/文字上的颜色（品红）做「透明+点击穿透」的键。
        # 绝不能用 white！因为「译」字是白色——若键色=white，会连白字一起变透明，
        # 白字区域就成了「点击穿透的洞」，点在字上会直接穿到后面的软件/桌面（用户实测 bug）。
        key = "#FF00FF"
        try:
            win.attributes("-transparentcolor", key)  # 四角键色→透明，呈圆球
        except Exception:
            pass
        win.geometry(f"{self.size}x{self.size}")
        self._place_initial()

        cv = tk.Canvas(win, width=self.size, height=self.size,
                       bg=key, highlightthickness=0)
        cv.pack(fill="both", expand=True)
        pad = 3
        # 配色跟随无敌主程序（theme.py）：主色青绿 + 深青绿描边
        self._oval_id = cv.create_oval(pad, pad, self.size - pad, self.size - pad,
                                       fill="#00BFA5", outline="#00897B", width=2)
        cv.create_text(self.size / 2, self.size / 2 + 1, text="译",
                       fill="white",
                       font=("Microsoft YaHei", int(self.size * 0.42), "bold"))
        self._cv = cv
        # 悬停变手型光标，提示「可点击 / 可拖动」
        win.config(cursor="hand2")

        win.bind("<Enter>", self._on_enter)
        win.bind("<Leave>", self._on_leave)
        win.bind("<ButtonPress-1>", self._on_press)
        win.bind("<B1-Motion>", self._on_drag)
        win.bind("<ButtonRelease-1>", self._on_release)
        win.bind("<Button-3>", self._on_right)
        return win

    def _place_initial(self):
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        x = sw - self.size - 12
        y = (sh - self.size) // 2
        self.win.geometry(f"+{x}+{y}")

    # ---- 交互 ----------------------------------------------------------
    def _on_enter(self, event=None):
        # 悬停高亮：圆身调亮 + 描边变主色，提示可交互。
        # 收起状态下（_edge 不为 None）只高亮、不弹回原位——保持收起位置，
        # 拖动即从收起位置开始（见 _on_drag / _on_release）。
        if self._cv is not None and self._oval_id is not None:
            self._cv.itemconfig(self._oval_id, fill="#00D6B8", outline="#00BFA5")
        self.win.attributes("-alpha", 0.9)
        self.win.lift()

    def _on_leave(self, event=None):
        # 离开时恢复默认外观与满透明度
        if self._cv is not None and self._oval_id is not None:
            self._cv.itemconfig(self._oval_id, fill="#00BFA5", outline="#00897B")
        self.win.attributes("-alpha", 0.9)
        # 若开启了吸边半隐藏：鼠标离开 2 秒后自动收起到最近屏幕边缘（露一小截）。
        # 但『翻译浮窗/设置/关于等卡片正开着』时暂停收起——用户此刻正要离开球去操作卡片，
        # 收起会打断操作（edge_suspend() 返回 True 即跳过）。
        if self._edge_enabled and not self._edge_suspended():
            if self._leave_timer is not None:
                self.win.after_cancel(self._leave_timer)
            self._leave_timer = self.win.after(2000, self._snap_to_edge)

    def _edge_suspended(self):
        """当前是否应暂停吸边（有浮窗/卡片打开）。回调缺失或异常时按『不暂停』处理。"""
        if callable(self.edge_suspend):
            try:
                return bool(self.edge_suspend())
            except Exception:
                return False
        return False

    # ---- 边界钳制（多屏感知，防把球拖出所有屏幕丢失） ----------------
    def _all_monitor_rects(self):
        """枚举所有显示器『工作区』列表 [(l,t,r,b), ...]，已排除各自任务栏。
        失败（非 Windows / API 异常 / 单屏）退回 [(0,0,sw,sh)]。多屏下用于让球能跨屏拖动。"""
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.windll.user32

                class _RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

                class _MONITORINFO(ctypes.Structure):
                    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                                ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

                rects = []

                def _cb(hmon, hdc, lprect, lparam):
                    mi = _MONITORINFO()
                    mi.cbSize = ctypes.sizeof(_MONITORINFO)
                    if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                        r = mi.rcWork
                        rects.append((r.left, r.top, r.right, r.bottom))
                    return True

                MONITORENUMPROC = ctypes.WINFUNCTYPE(
                    wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.POINTER(_RECT), wintypes.LPARAM)
                user32.EnumDisplayMonitors.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p, MONITORENUMPROC, wintypes.LPARAM]
                user32.EnumDisplayMonitors.restype = wintypes.BOOL
                user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(_cb), 0)
                if rects:
                    return rects
            except Exception:
                pass
        try:
            return [(0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight())]
        except Exception:
            return []

    def clamp_to_visible(self, x, y):
        """多屏感知边界钳制，返回钳制后的 (x, y)。供外部（controller 程序化移球）复用。"""
        return self._clamp(x, y)

    def _clamp(self, x, y):
        """多屏感知边界钳制：允许球跨任意显示器自由拖动，但绝不整颗飞出所有屏丢失。
        - 只要球矩形与『任一』显示器工作区有 >=keep 的交集（含跨屏过渡时贴着边界的位置），
          就不钳制，因此能平滑拖过屏间边界、拖到第二/第三块屏；
        - 仅当球完全（或过多）落在所有屏之外时，才拉回距其最近的显示器工作区。"""
        rects = self._all_monitor_rects()
        if not rects:
            return x, y
        keep = max(12, int(self.size * 0.2))   # 至少保留在屏内的像素
        bx0, by0, bx1, by1 = x, y, x + self.size, y + self.size
        for (l, t, r, b) in rects:
            ix0, iy0 = max(bx0, l), max(by0, t)
            ix1, iy1 = min(bx1, r), min(by1, b)
            if ix1 > ix0 and iy1 > iy0 and (ix1 - ix0) >= keep and (iy1 - iy0) >= keep:
                return x, y
        # 球已完全/过多在屏外 → 拉回最近的显示器工作区
        cx, cy = x + self.size / 2, y + self.size / 2
        def _dist(R):
            px = max(R[0], min(cx, R[2]))
            py = max(R[1], min(cy, R[3]))
            return (cx - px) ** 2 + (cy - py) ** 2
        l, t, r, b = min(rects, key=_dist)
        x_min = l - (self.size - keep)
        x_max = r - keep
        y_min = t - (self.size - keep)
        y_max = b - keep
        return max(x_min, min(x, x_max)), max(y_min, min(y, y_max))

    def _on_press(self, event):
        self._drag = True
        self._moved = False
        # 存储『按下时鼠标与窗口左上角的偏移』——后续拖动用绝对定位
        # （x = event.x_root - offset），不再每帧读 winfo_x() 算增量，
        # 避免 WM 异步导致 winfo_x() 滞后→增量偏→球抖。
        self._offset_x = event.x_root - self.win.winfo_x()
        self._offset_y = event.y_root - self.win.winfo_y()
        self._init_x = self.win.winfo_x()
        self._init_y = self.win.winfo_y()
        # 按下即取消「离开后吸边」的待触发计时器（避免一按就吸边）
        if self._leave_timer is not None:
            self.win.after_cancel(self._leave_timer)
            self._leave_timer = None

    def _on_drag(self, event):
        if not self._drag:
            return
        # 绝对定位：从鼠标全局坐标减去初始偏移，不读 winfo_x/y（消除 WM 异步滞后抖动）
        x = event.x_root - self._offset_x
        y = event.y_root - self._offset_y
        if not self._moved:
            if abs(x - self._init_x) > 4 or abs(y - self._init_y) > 4:
                self._moved = True
        # 边界钳制：允许拖到边缘只露一小截，但绝不整颗丢出屏幕外
        x, y = self._clamp(x, y)
        self.win.geometry(f"+{x}+{y}")
        # 节流：on_move 回调（联动弹窗）每 ~30ms 最多触发一次，
        # 避免每帧都做 ball+panel 双 geometry 更新导致 WM 重绘跟不上→视觉抖动。
        # 球本身全帧率移动（手感丝滑），面板 30fps 足够平滑、人眼几乎看不出延迟。
        now = _time.monotonic()
        if callable(self.on_move) and (now - self._last_move_ts) >= 0.030:
            self.on_move(x, y)
            self._last_move_ts = now

    def _on_release(self, event):
        self._drag = False
        # 拖动结束：无论节流是否跳过了最后几帧，都补发一次最终位置同步弹窗
        if self._moved and callable(self.on_move):
            self.on_move(self.win.winfo_x(), self.win.winfo_y())
        if not self._moved and callable(self.on_click):
            self.on_click()
        # 拖动（真移动）后清除收起标记：球已被用户重新摆位，不再是"收起在边缘"状态；
        # 下次鼠标离开会重新按当前位置判断收边。
        if self._moved:
            self._edge = None
        # 拖动结束（或仅点击后松手）都通知外部记录最终位置，用于持久化
        if callable(self.on_drop):
            self.on_drop(self.win.winfo_x(), self.win.winfo_y())

    def _on_right(self, event):
        self._show_menu(event)

    def _show_menu(self, event):
        if self._menu is None:
            self._menu = tk.Menu(self.win, tearoff=0)
            if callable(self.on_text):
                self._menu.add_command(label="文本翻译", command=self._do_text)
                self._menu.add_separator()
            self._menu.add_command(label="隐藏到托盘", command=self._do_hide)
            self._menu.add_separator()
            if callable(self.on_settings):
                self._menu.add_command(label="设置", command=self._do_settings)
            if callable(self.on_about):
                self._menu.add_command(label="关于", command=self._do_about)
            self._menu.add_separator()
            self._menu.add_command(label="退出翻译插件", command=self._do_exit)
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _do_exit(self):
        if callable(self.on_exit):
            self.on_exit()

    def _do_hide(self):
        if callable(self.on_hide):
            self.on_hide()

    def destroy(self):
        if self._leave_timer is not None and self.win is not None:
            try:
                self.win.after_cancel(self._leave_timer)
            except Exception:
                pass
        self._leave_timer = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None

    # ---- 吸边半隐藏（默认关闭，设置里可开启） -------------------------
    def set_edge_enabled(self, enabled: bool):
        """开/关『鼠标离开 2 秒后自动收起到屏幕边缘』。关闭时取消待触发的计时器；
        若当前正处于收起状态，则把球拉回屏内（避免关掉开关后球仍半隐在边缘）。"""
        self._edge_enabled = bool(enabled)
        if self._leave_timer is not None and self.win is not None:
            try:
                self.win.after_cancel(self._leave_timer)
            except Exception:
                pass
            self._leave_timer = None
        if not self._edge_enabled and self._edge is not None:
            self.uncollapse()

    def uncollapse(self, target=None):
        """从收起(吸边)状态恢复到屏内可见。

        target=(x, y)：恢复到该位置（经多屏钳制），典型用于『托盘显示』时回到收起前的
                      最后可见位置；
        否则：按当前收起边，把球拉回对应边缘内侧（关掉吸边开关时调用）。
        两种情况都会清除收起标记 _edge 与待触发的计时器。"""
        if self.win is None:
            return
        # 取消可能待触发的『离开后吸边』计时器
        if self._leave_timer is not None:
            try:
                self.win.after_cancel(self._leave_timer)
            except Exception:
                pass
            self._leave_timer = None
        # 指定恢复到某位置（如托盘唤回时回到收起前的最后位置）
        if target is not None:
            try:
                tx, ty = int(target[0]), int(target[1])
            except Exception:
                tx, ty = None, None
            if tx is not None:
                x, y = self._clamp(tx, ty)
                self._edge = None
                try:
                    self.win.geometry(f"+{x}+{y}")
                    self.win.attributes("-alpha", 0.9)
                except Exception:
                    pass
                return
        # 否则按当前收起边拉回屏内
        if self._edge is None:
            try:
                self.win.attributes("-alpha", 0.9)
            except Exception:
                pass
            return
        try:
            x = self.win.winfo_x()
            y = self.win.winfo_y()
        except Exception:
            self._edge = None
            return
        rects = self._all_monitor_rects()
        if not rects:
            self._edge = None
            return
        cx, cy = x + self.size / 2, y + self.size / 2
        cur = None
        for R in rects:
            if R[0] <= cx <= R[2] and R[1] <= cy <= R[3]:
                cur = R
                break
        if cur is None:
            def _d(R):
                px = max(R[0], min(cx, R[2]))
                py = max(R[1], min(cy, R[3]))
                return (cx - px) ** 2 + (cy - py) ** 2
            cur = min(rects, key=_d)
        l, t, r, b = cur
        inset = 6
        if self._edge == "l":
            x = l + inset
        elif self._edge == "r":
            x = r - self.size - inset
        elif self._edge == "t":
            y = t + inset
        elif self._edge == "b":
            y = b - self.size - inset
        self._edge = None
        x, y = self._clamp(x, y)
        try:
            self.win.geometry(f"+{x}+{y}")
            self.win.attributes("-alpha", 0.9)
        except Exception:
            pass

    def _snap_to_edge(self):
        """把球收起到最近的屏幕边缘，只露一小截并降低透明度（半隐藏）。
        收起后保持在该位置（_edge 记入方向）；悬停只高亮不弹回，拖动即从收起位置开始。
        不弹任何提示。"""
        self._leave_timer = None
        if self.win is None:
            return
        # 保险：若定时器待触发期间恰好打开了浮窗/卡片，触发时再确认一次，不收起
        if self._edge_suspended():
            return
        rects = self._all_monitor_rects()
        if not rects:
            return
        try:
            x = self.win.winfo_x()
            y = self.win.winfo_y()
        except Exception:
            return
        cx = x + self.size / 2
        cy = y + self.size / 2
        # 选球中心当前所在的屏幕（否则副屏坐标会被错算）
        cur = None
        for R in rects:
            if R[0] <= cx <= R[2] and R[1] <= cy <= R[3]:
                cur = R
                break
        if cur is None:
            def _d(R):
                px = max(R[0], min(cx, R[2])); py = max(R[1], min(cy, R[3]))
                return (cx - px) ** 2 + (cy - py) ** 2
            cur = min(rects, key=_d)
        l, t, r, b = cur
        d_l = cx - l; d_r = r - cx; d_t = cy - t; d_b = b - cy
        m = min(d_l, d_r, d_t, d_b)
        peek = max(14, int(self.size * 0.35))   # 露出的那一小截：比之前更明显，防止"以为消失"
        if m == d_l:
            self.win.geometry(f"+{-self.size + peek}+{y}"); self._edge = "l"
        elif m == d_r:
            self.win.geometry(f"+{r - peek}+{y}"); self._edge = "r"
        elif m == d_t:
            self.win.geometry(f"+{x}+{-self.size + peek}"); self._edge = "t"
        else:
            self.win.geometry(f"+{x}+{b - peek}"); self._edge = "b"
        self.win.attributes("-alpha", 0.85)   # 收起后略降透明度作提示，但仍清晰可见（不"消失"）

    def _do_settings(self):
        if callable(self.on_settings):
            self.on_settings()

    def _do_about(self):
        if callable(self.on_about):
            self.on_about()

    def _do_text(self):
        if callable(self.on_text):
            self.on_text()
