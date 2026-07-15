"""翻译结果浮窗（tkinter）：背景=整张截图，上面标红框+1234编号，右侧列译文。

设计（按你的要求）：
  - 浮窗背景就是刚刚截取的整张屏幕截图（缩放铺满左半边）
  - 每个文字块在背景图上用红框圈出，左上角标大号序号 1234
  - 浮窗右侧半透明栏按序号列出「原文 → 译文」+ 一句简短中文描述
  - 分阶段刷新体验：
      快捷键触发 → 立即 show_screenshot() 显示截图 + "识别中…"
                → OCR/视觉完成 show_loading() 画红框 + "翻译中…"
                → 翻译完成 set_translations() 填译文 + "完成"
  - 右侧字号随浮窗整体大小同步缩放
  - 点 × 关闭浮窗时同步退出整个程序
用系统窗口标题栏拖动/关闭、可缩放、置顶。由 controller 在后台线程调用刷新。

注意：tkinter 不是线程安全的，所有 UI 改动都通过 root.after(0, ...) 切回面板线程。
"""

import threading
from typing import List, Dict, Any, Optional

import tkinter as tk
from PIL import Image, ImageDraw, ImageFont, ImageTk


class _FitRow(tk.Frame):
    """单行按钮栏：所有按钮永远排在同一行，窗口变窄时自动缩小字号把整排塞进一行，
    既不换行、也不裁掉；窗口够宽时恢复基础字号。

    与『换行栏』的区别：换行栏在窄窗会掉到第二行（你要的就是不要第二行），
    本栏改为『整体缩放字号』——一行到底。"""
    _BASE_FS = 11          # 基础字号（窗口够宽时）
    _MIN_FS = 8            # 最小字号（再小就不可读；极窄窗下允许轻微溢出而非换行/裁切）
    _PAD = 4               # 按钮间水平间距（像素）

    def __init__(self, master=None, bg=None, **kw):
        super().__init__(master, bg=bg, **kw)
        self._kids = []
        self._fs = self._BASE_FS
        self._fitting = False
        self._last_avail = 0      # 上次适配时的可用宽度（没变化就跳过，避免回弹抽动）
        self.bind("<Configure>", lambda e: self.after_idle(self._fit))
        # 兜底：首帧布局时序万一没触发 Configure，也能把按钮摆出来
        try:
            self.after(30, self._fit)
        except Exception:
            pass

    def add(self, widget):
        # 记录按钮基础字体（家族 + 字重），供后续整体缩放字号时复原样式
        f = widget.cget("font")
        fam, weight = "Microsoft YaHei", "bold"
        if isinstance(f, (tuple, list)) and f:
            fam = f[0]
            weight = f[2] if len(f) > 2 else "normal"
        widget._basefont = (fam, weight)
        widget.pack(side="left", padx=self._PAD // 2)
        self._kids.append(widget)
        return widget

    def _set_font(self, fs):
        fs = max(self._MIN_FS, min(self._BASE_FS, int(round(fs))))
        if fs == self._fs:
            return
        self._fs = fs
        for k in self._kids:
            try:
                fam, weight = k._basefont
                k.config(font=(fam, fs, weight))
            except Exception:
                pass

    def _fit(self):
        """按当前可用宽度把整排按钮缩放到一行内：够宽则恢复基础字号，溢出则等比缩小。"""
        if self._fitting:
            return
        self._fitting = True
        try:
            avail = self.winfo_width() - 4
            if avail <= 1 or not self._kids:
                return
            # 宽度没变化就不重算——掐断『缩放→触发Configure→再缩放』的回弹死循环
            if avail == self._last_avail:
                return
            self._last_avail = avail
            n = len(self._kids)
            pad_total = self._PAD * (n - 1)
            total = sum(k.winfo_reqwidth() for k in self._kids) + pad_total
            if total <= avail:
                # 够宽：尽量恢复到基础字号（更清晰），但恢复后仍超宽则取折中字号
                if self._fs < self._BASE_FS:
                    self._set_font(self._BASE_FS)
                    total2 = sum(k.winfo_reqwidth() for k in self._kids) + pad_total
                    if total2 > avail:
                        self._set_font(max(self._MIN_FS, self._BASE_FS * avail / total2))
                return
            # 溢出：按可用宽度等比缩小字号（带 0.92 余量避免反复横跳）
            scale = avail / total
            newfs = max(self._MIN_FS, int(self._fs * scale * 0.92))
            self._set_font(newfs)
            # 收敛校验：缩放后若仍溢出（按钮宽度非完全线性），直接压到最小字号
            if newfs > self._MIN_FS:
                total3 = sum(k.winfo_reqwidth() for k in self._kids) + pad_total
                if total3 > avail:
                    self._set_font(self._MIN_FS)
        except Exception:
            pass
        finally:
            self._fitting = False


class TranslatorPanel:
    def __init__(self, master=None):
        self._master = master          # 外部 Tk/Toplevel 根；None=独立自建 Tk
        self._standalone = (master is None)
        self.root = None
        self._thread = None
        self._photo = None          # 保持 PhotoImage 引用，避免被 GC
        self._canvas = None
        self._list_text = None
        self._title_label = None
        self._status_label = None
        self._side = None          # 右侧译文栏 Frame（用于随窗口缩放宽度）
        self._src_image = None      # 原始截图（用于按窗口尺寸重绘）
        self._blocks = []
        self._items = []
        self._status = "就绪"       # 识别中… / 翻译中… / 完成 / 出错:…
        self._sized = False         # 是否已按截图比例设过窗口大小
        self._min_w = 560           # 窗口最小宽度（工具栏完整展示所需，_build_window 实测覆盖）
        self._min_h = 360           # 窗口最小高度
        self._ui_scale = 1.0        # 字号缩放系数（随窗口大小变化）
        self._pending_redraw = None # 拖拽防抖：待执行的整图重绘任务 id
        self._drag_x = 0
        self._drag_y = 0
        self.on_close = None        # 外部设置：点×时调用（隐藏 or 退出，由调用方决定）
        self.on_capture = None      # 外部设置：点「截取当前页面」时调用（悬浮球模式）
        self.on_translate = None    # 外部设置：点「翻译当前页面」时调用（悬浮球模式）
        self.on_text_translate = None  # 外部设置：文本翻译，传入 (text)，结果经 set_text_result 回填
        self._mode = "screen"       # "screen"=截图翻译模式 / "text"=文本翻译模式
        self._text_frame = None     # 文本模式下的输入区容器（与左侧 canvas 互斥显示）
        self._text_in = None        # 文本输入多行框
        self._text_result = ""      # 当前文本翻译结果
        self._text_status = ""      # 文本模式状态栏文字
        self._btn_mode_screen = None  # 工具栏「截图翻译」模式按钮（选中态高亮）
        self._btn_mode_text = None    # 工具栏「文本翻译」模式按钮（选中态高亮）
        self._btn_cap = None          # 工具栏「截取当前页面」按钮（文本模式下禁用）
        self._btn_tr = None           # 工具栏「翻译当前页面」按钮（文本模式下禁用）
        self._ready = threading.Event()   # 窗口构建完成信号（后台线程模式用）
        self._error = None                # 构建时若抛异常，存这里供外部诊断
        self._pending_on_ready = None     # <Map> 后调用的首帧渲染回调
        self._first_rendered = False      # 首帧是否已渲染（<Map>/兜底 二选一）
        self._canvas_w = 0                # canvas 的「预期宽度」（_size_to_image 算出，首帧兜底用）
        self._canvas_h = 0                # canvas 的「预期高度」

    def run(self):
        """在独立守护线程里启动 tkinter 主循环。"""
        self._thread = threading.Thread(target=self._build, daemon=True)
        self._thread.start()

    def _build_window(self):
        """构建 UI 骨架（不在此方法里进入 mainloop）。
        若给了 master，则作为 Toplevel 挂其下（与悬浮球共享同一 Tk 根，由外部统一 mainloop 驱动）；
        否则自建独立 Tk（run_panel 独立测试用）。依附模式默认 withdraw，等触发时才显示。"""
        if self._master is not None:
            root = tk.Toplevel(self._master)
        else:
            root = tk.Tk()
        root.title("翻译浮窗")
        root.attributes("-topmost", True)
        # 默认窗口按『正常电脑屏幕截屏』的 16:9 比例预设左侧画布框，
        # 让刚打开时左侧框形状就和「截取当前页面」后（屏幕截图多为 16:9）完全一致，而非方形。
        # 左侧 canvas 占 body 的 0.66，故整窗宽 = canvas高×16/9 ÷ 0.66；整窗高 = canvas高 + 工具栏44。
        _screen_ratio = 16.0 / 9.0
        _canvas_h0 = 340
        root.geometry(f"{int(round(_canvas_h0 * _screen_ratio / 0.66))}x{_canvas_h0 + 44}")
        root.configure(bg="#2b2f3a")
        if not self._standalone:
            root.withdraw()   # 依附模式：翻译浮窗先隐藏，点球/热键才显示

        # 不画自定义标题栏：直接用系统窗口标题栏（可拖动 + 系统×关闭），
        # 并把系统×绑定到 _on_close，确保点关闭时执行外部清理并退出程序。
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        # 顶部工具栏：单行自适应按钮栏（窗口变窄时整体缩小字号，永远只占一行、不裁切）。
        # 两个独立的『模式』按钮清晰区分「截图翻译 / 文本翻译」，不再由一个按钮来回切换。
        toolbar = _FitRow(root, bg="#00897B")
        toolbar.pack(side="top", fill="x")

        def _mk(text, bg, cmd):
            return tk.Button(toolbar, text=text, bg=bg, fg="white",
                             activebackground="#009e8a", relief="flat",
                             font=("Microsoft YaHei", 11, "bold"), command=cmd)

        self._btn_mode_screen = toolbar.add(_mk("截图翻译", "#00BFA5", lambda: self._set_mode("screen")))
        self._btn_mode_text = toolbar.add(_mk("文本翻译", "#00BFA5", lambda: self._set_mode("text")))
        self._btn_cap = toolbar.add(_mk("截取当前页面", "#00BFA5", self._fire_capture))
        self._btn_tr = toolbar.add(_mk("翻译当前页面", "#00BFA5", self._fire_translate))
        toolbar.add(_mk("复制译文", "#00BFA5", self._copy_result))
        self._update_mode_buttons()

        # 设定最小窗口宽度 = 工具栏在基础字号(11)下完整展示所需宽度 + 余量。
        # 这样窗口再窄也不会触发顶栏字号缩放，从根上消除「导航项抽搐」。
        try:
            toolbar.update_idletasks()
            self._min_w = max(560, toolbar.winfo_reqwidth() + 12)
            self._min_h = 360
            root.minsize(self._min_w, self._min_h)
        except Exception:
            self._min_w, self._min_h = 560, 360
            root.minsize(560, 360)

        # 主区：左=截图背景(canvas)，右=译文栏
        body = tk.Frame(root, bg="#2b2f3a")
        body.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(body, bg="#2b2f3a", highlightthickness=0)
        self._canvas.grid(row=0, column=0, sticky="nsew")

        # 文本翻译输入区：与左侧 canvas 互斥显示（同一格 grid，靠 grid_remove 切换）。
        # 默认隐藏，点工具栏「文本翻译」才出现；右侧译文栏(side)两种模式共用、不变。
        text_frame = tk.Frame(body, bg="#2b2f3a")
        text_frame.grid(row=0, column=0, sticky="nsew")
        text_frame.grid_remove()
        self._text_frame = text_frame

        # 文本模式内部用 grid 布局：第0行=输入区(可伸缩,weight=1)，
        # 第1行=按钮行(固定高度、贴底)。无论窗口多矮，底部「翻译/清空」都恒定占据自身高度、
        # 永远贴底可见，绝不会被输入框(默认 height=24 行)挤到可视区外或被压住。
        text_frame.grid_columnconfigure(0, weight=1)
        text_frame.grid_rowconfigure(0, weight=1, minsize=80)
        text_frame.grid_rowconfigure(1, weight=0)

        in_fr = tk.Frame(text_frame, bg="#2b2f3a")
        in_fr.grid(row=0, column=0, sticky="nsew", padx=8, pady=(8, 4))
        tk.Label(in_fr, text="粘贴或输入要翻译的内容：", bg="#2b2f3a", fg="#cfcfcf",
                 font=("Microsoft YaHei", 11), anchor="w").pack(fill="x", pady=(0, 4))
        in_box = tk.Frame(in_fr, bg="#2b2f3a")
        in_box.pack(fill="both", expand=True)
        in_txt = tk.Text(in_box, wrap="word", font=("Microsoft YaHei", 12),
                         relief="solid", bd=1, bg="#ffffff", fg="#222222",
                         width=12, height=8)
        in_txt.pack(side="left", fill="both", expand=True)
        in_sb = tk.Scrollbar(in_box, command=in_txt.yview)
        in_txt.config(yscrollcommand=in_sb.set)
        in_sb.pack(side="right", fill="y")
        self._text_in = in_txt

        # 文本模式的操作按钮：只有「翻译 / 清空」两个小按钮，永远不会超出一行，
        # 用普通 Frame 直接横排即可（无需自适应缩放，反而更稳、不会被裁切）。
        # 复制译文统一放在顶部工具栏（截图/文本两种模式都可用）。
        btn_fr = tk.Frame(text_frame, bg="#2b2f3a")
        btn_fr.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        tk.Button(btn_fr, text="翻译", bg="#00BFA5", fg="white",
                  activebackground="#009e8a", relief="flat",
                  font=("Microsoft YaHei", 11, "bold"),
                  command=self._fire_text_translate).pack(side="left", padx=4)
        tk.Button(btn_fr, text="清空", bg="#eef6f4", fg="#666666",
                  activebackground="#e3e3e3", relief="flat",
                  font=("Microsoft YaHei", 10),
                  command=self._clear_text).pack(side="left", padx=4)

        side = tk.Frame(body, bg="#fbfaf7")
        side.grid(row=0, column=1, sticky="nsew")
        self._side = side
        self._title_label = tk.Label(side, text="译文", bg="#fbfaf7", fg="#5f5e5a",
                                     font=("Microsoft YaHei", 12, "bold"),
                                     anchor="w", padx=10, pady=6)
        self._title_label.pack(fill="x")
        self._status_label = tk.Label(side, text="", bg="#fbfaf7", fg="#9a9893",
                                      font=("Microsoft YaHei", 9),
                                      anchor="w", padx=10, pady=4)
        self._status_label.pack(fill="x")
        # 注意：Text 默认 width=80（约80字符宽），会把它所在的列天然撑得很宽，
        # 既破坏左右 66:34 的固定比例，又把左侧（截图框/输入框/底部按钮）挤窄导致按钮被裁。
        # 故显式给一个很小的 width，让它靠 fill=both 去填满所属列，而非反过来撑大列。
        self._list_text = tk.Text(side, bg="#fbfaf7", fg="#2c2c2a",
                                  font=("Microsoft YaHei", 12), wrap="word",
                                  width=12,
                                  bd=0, highlightthickness=0, padx=10, pady=4,
                                  spacing2=4)
        self._list_text.pack(fill="both", expand=True)
        self._list_text.insert("1.0", "按热键（默认 Ctrl+Shift+T）开始翻译…")
        self._list_text.config(state="disabled")

        # 左右列固定比例 66:34（用 uniform 锁定同一权重组，比例严格恒定，不随窗口尺寸变化）。
        # 两列的子控件都 sticky="nsew" 填满各自格子，且 Text 偏好宽度已设小，
        # 不会反过来撑大列——从而无论窗口多宽多窄，左侧框:右侧框 始终是 66:34。
        body.grid_columnconfigure(0, weight=66, uniform="pane")
        body.grid_columnconfigure(1, weight=34, uniform="pane")
        body.grid_rowconfigure(0, weight=1)

        # 窗口缩放时：用防抖处理函数（立即改右栏宽度，整图重绘延后合并）
        root.bind("<Configure>", self._on_configure)

        self.root = root

    def _build(self):
        """后台线程入口：构建 UI。仅独立模式进入 mainloop（供 run() 后台线程用）；
        依附模式的 mainloop 由外部统一根驱动。"""
        try:
            self._build_window()
            self._ready.set()
            if self._standalone:
                self.root.mainloop()
        except Exception as e:
            self._error = e
            import traceback
            traceback.print_exc()
            raise

    def run_sync(self, on_ready=None):
        """主线程构建窗口。
        - 独立模式（master=None）：构建后进入 mainloop（run_panel 测试用，最稳）。
        - 依附模式（给了 master）：构建 + 首帧渲染后返回，由外部根 mainloop 驱动。
        首帧渲染在 mainloop() 之前同步做：_size_to_image() 已算出「预期尺寸」并存好，
        _redraw() 优先用真实尺寸、拿不到就用预期尺寸兜底——不依赖窗口是否被系统真正映射、
        也不依赖 canvas.winfo_width() 在首帧是否就绪（这正是之前『只显示译文』的根因）。
        另设 600ms 兜底再画一次，确保最终一致。
        """
        try:
            self._build_window()
            self._ready.set()
            self.root.update_idletasks()
            if not self._standalone:
                # 依附模式：不进 mainloop，由外部根统一驱动；仅同步首帧渲染即返回
                if callable(on_ready):
                    try:
                        on_ready()
                    except Exception:
                        import traceback
                        traceback.print_exc()
                return
            if callable(on_ready):
                try:
                    on_ready()
                except Exception:
                    import traceback
                    traceback.print_exc()
                # 兜底：首帧若因时序没画好，600ms 后再画一次（幂等）
                self.root.after(600, lambda: self._safe_first_render(on_ready))
            self.root.mainloop()
        except Exception as e:
            self._error = e
            import traceback
            traceback.print_exc()
            raise

    def _safe_first_render(self, on_ready):
        # 兜底：首帧若因时序没画全，再画一次（on_ready 幂等，可重复调）
        try:
            if callable(on_ready):
                on_ready()
        except Exception:
            pass

    def build(self):
        """主线程同步构建窗口（不进 mainloop），供外部根统一调度（悬浮球模式用）。"""
        self._build_window()
        self._ready.set()

    def render_now(self, image, blocks, items):
        """主线程同步渲染（mock 首帧用）。不绕 after(0)，确保窗口可见后一次画全。"""
        if self.root is None:
            return
        self._show_screenshot(image)
        self._show_loading(image, blocks)
        self._set_translations(items)

    def wait_ready(self, timeout=10):
        """等待窗口构建完成（后台线程模式用）。返回是否就绪。"""
        return self._ready.wait(timeout)

    def _start_move(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _on_move(self, event):
        if self.root is None:
            return
        x = self.root.winfo_x() + (event.x - self._drag_x)
        y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{x}+{y}")

    # ------------------------------------------------------------------
    # 对外刷新接口（线程安全，可从任意线程调用）
    # ------------------------------------------------------------------

    def show_screenshot(self, image: Optional[Image.Image]):
        """阶段1：立即显示截图 + 状态『识别中…』（翻译/识别还没好）。"""
        if self.root is None:
            return
        self.root.after(0, lambda: self._show_screenshot(image))

    def show_loading(self, image: Optional[Image.Image], blocks: List[Dict[str, Any]]):
        """阶段2：画上红框编号 + 状态『翻译中…』。"""
        if self.root is None:
            return
        self.root.after(0, lambda: self._show_loading(image, blocks or []))

    def set_translations(self, items: List[Dict[str, Any]]):
        """阶段3：填右侧译文 + 状态『完成』。"""
        if self.root is None:
            return
        self.root.after(0, lambda: self._set_translations(items or []))

    def set_error(self, msg: str):
        if self.root is None:
            return
        self.root.after(0, lambda: self._set_error(msg))

    def update_result(self, image, blocks, items):
        """兼容旧调用：一次性显示红框+译文。"""
        if self.root is None:
            return
        self.root.after(0, lambda: self._show_loading(image, blocks or []))
        self.root.after(0, lambda: self._set_translations(items or []))

    # ------------------------------------------------------------------
    # 悬浮球模式新增：截取预览 / 弹窗贴球定位 / 工具栏按钮分发
    # ------------------------------------------------------------------

    def show_capture_preview(self, image: Optional[Image.Image]):
        """「截取当前页面」：仅把截图放进左侧预览，不翻译；可重复调用覆盖。"""
        if self.root is None:
            return
        self.root.after(0, lambda: self._show_capture_preview(image))

    def set_position_near(self, anchor_x: int, anchor_y: int, anchor_size: int, side: str = "right", screen=None):
        """把浮窗贴在悬浮球旁边（side='left'/'right'），营造『从球衍生』的观感。
        screen: 球所在屏幕的全局范围 (sx0, sy0, sw, sh)；为 None 时退回主屏（单屏/独立测试安全）。"""
        if self.root is None:
            return
        # 拖动球时本方法会被高频调用：这里只读『上次已知』尺寸做钳制，
        # 绝不再 update_idletasks()（那会强制同步处理所有挂起 idle 任务，拖快时浮窗发顿）。
        w = self.root.winfo_width() or 520
        h = self.root.winfo_height() or 380
        gap = 8
        x = anchor_x + anchor_size + gap if side == "right" else anchor_x - w - gap
        y = anchor_y
        # 边界钳制基于『球所在屏幕的全局范围』，而非主屏局部尺寸——否则双显示器下
        # 副屏坐标为负或 >主屏宽时，面板会被错拉回主屏、与球分离半个屏幕。
        if screen is not None:
            sx0, sy0, sw, sh = screen
        else:
            sx0, sy0 = 0, 0
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
        if x < sx0:
            x = sx0
        if y < sy0:
            y = sy0
        if x + w > sx0 + sw:
            x = max(sx0, sx0 + sw - w)
        if y + h > sy0 + sh:
            y = max(sy0, sy0 + sh - h)
        self.root.geometry(f"+{x}+{y}")
        return x, y   # 返回期望位置，供控制器以『目标』而非窗口实际坐标记基准（杜绝首帧位移错算）

    def _fire_capture(self):
        if callable(self.on_capture):
            self.on_capture()
        elif self.root is not None:
            self._set_error("未连接控制器：请通过 controller 的 run_with_ball / start 启动。")

    def _fire_translate(self):
        if callable(self.on_translate):
            self.on_translate()
        elif self.root is not None:
            self._set_error("未连接控制器：请通过 controller 的 run_with_ball / start 启动。")

    def _copy_result(self):
        """复制当前可见译文：文本模式复制 _text_result，截图模式复制 _items 列表。"""
        if self._mode == "text":
            s = (self._text_result or "").strip()
            if not s:
                self._text_status = "没有可复制的译文"
                self._render_list()
                return
            try:
                if self.root:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(s)
                self._text_status = "已复制译文到剪贴板 ✓"
            except Exception:
                self._text_status = "复制失败：剪贴板不可用"
            self._render_list()
            return
        # —— 以下为截图模式原逻辑 ——
        if not self._items:
            self._flash_status("没有可复制的译文")
            return
        lines = []
        for i, item in enumerate(self._items, 1):
            orig = item.get("orig", "")
            trans = item.get("trans", "") or "（翻译失败）"
            lines.append(f"{i}. {orig} → {trans}")
        text = "\n".join(lines)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self._flash_status("已复制译文到剪贴板 ✓")
        except Exception:
            self._flash_status("复制失败：剪贴板不可用")

    # ------------------------------------------------------------------
    # 文本翻译模式：与截图翻译共用同一个浮窗（工具栏「文本翻译」切换）
    # ------------------------------------------------------------------
    def _set_mode(self, mode):
        """明确切换到『截图翻译』(screen) 或『文本翻译』(text) 模式。
        两个模式用顶部分离的按钮区分，不再靠同一个按钮来回切换；左侧 canvas / 文本输入区互斥显示。"""
        if self.root is None or mode == self._mode:
            return
        self._mode = mode
        if mode == "text":
            self._canvas.grid_remove()
            self._text_frame.grid()
            if self._title_label:
                self._title_label.config(text="文本翻译")
            self._text_status = ""
            self._render_list()
            if self._text_in is not None:
                self._text_in.focus_set()
        else:
            self._text_frame.grid_remove()
            self._canvas.grid()
            if self._title_label:
                self._title_label.config(text="译文")
            # 回到截图模式：按当前状态重绘右侧（保留已截图的译文）
            self._redraw()
        self._update_mode_buttons()

    def _update_mode_buttons(self):
        """根据当前模式更新模式按钮高亮，并启用/禁用截图专用按钮（文本模式下禁用）。"""
        if self._mode == "text":
            if self._btn_mode_text:
                self._btn_mode_text.config(bg="#00897B")
            if self._btn_mode_screen:
                self._btn_mode_screen.config(bg="#00BFA5")
            if self._btn_cap:
                self._btn_cap.config(state="disabled")
            if self._btn_tr:
                self._btn_tr.config(state="disabled")
        else:
            if self._btn_mode_screen:
                self._btn_mode_screen.config(bg="#00897B")
            if self._btn_mode_text:
                self._btn_mode_text.config(bg="#00BFA5")
            if self._btn_cap:
                self._btn_cap.config(state="normal")
            if self._btn_tr:
                self._btn_tr.config(state="normal")

    def set_mode_text(self):
        """供外部把浮窗切到文本翻译模式（如从球右键菜单『文本翻译』进入）。"""
        if self.root is None:
            return
        if self._mode != "text":
            self.root.after(0, lambda: self._set_mode("text"))

    def _fire_text_translate(self):
        """点『翻译』：取出输入框文本，回调外部 on_text_translate（后台翻译），
        结果经 set_text_result 回填。"""
        if self._mode != "text" or self._text_in is None:
            return
        text = self._text_in.get("1.0", "end").strip()
        if not text:
            self._text_status = "请先输入或粘贴要翻译的内容"
            self._render_list()
            return
        self._text_status = "翻译中…"
        self._text_result = ""
        self._render_list()
        if callable(self.on_text_translate):
            self.on_text_translate(text)

    def _clear_text(self):
        if self._text_in is not None:
            self._text_in.delete("1.0", "end")
        self._text_result = ""
        self._text_status = ""
        self._render_list()
        if self._text_in is not None:
            self._text_in.focus_set()

    def set_text_result(self, text: str):
        """文本翻译结果回填（线程安全，可从任意线程调用）。"""
        if self.root is None:
            return
        self.root.after(0, lambda: self._set_text_result(text or ""))

    def _set_text_result(self, text):
        self._text_result = text
        self._text_status = "完成 ✓"
        self._render_list()

    def _render_text_list(self, msg: str = None):
        # 文本模式：左侧是输入区，右侧(_list_text)显示译文
        if self._status_label:
            self._status_label.config(text=self._text_status or "文本翻译")
        self._list_text.config(state="normal")
        self._list_text.delete("1.0", "end")
        if msg:
            self._list_text.insert("1.0", f"出错了：\n{msg}")
        elif self._text_status == "翻译中…":
            self._list_text.insert("1.0", "正在翻译…")
        elif self._text_result:
            self._list_text.insert("1.0", f"译文：\n{self._text_result}")
        else:
            self._list_text.insert("1.0",
                "在左侧粘贴或输入要翻译的内容，点「翻译」即可。\n\n支持多行文本。")
        self._list_text.config(state="disabled")

    def _flash_status(self, msg: str, ms: int = 1800):
        """临时把状态栏文字改为 msg，ms 毫秒后恢复为当前真实状态。"""
        if self._status_label is None or self.root is None:
            return
        self._status_label.config(text=msg)
        self.root.after(ms, lambda: self._status_label.config(text=self._status)
                        if self._status_label is not None else None)

    def _show_capture_preview(self, image):
        self._src_image = image
        self._blocks = []
        self._items = []
        self._status = "已截取，点击「翻译当前页面」开始翻译"
        self._size_to_image(image)
        self._redraw()

    # ------------------------------------------------------------------
    # 内部实现（均在 UI 线程执行）
    # ------------------------------------------------------------------

    def _show_screenshot(self, image):
        self._src_image = image
        self._blocks = []
        self._items = []
        self._status = "识别中…"
        self._size_to_image(image)
        self._redraw()

    def _show_loading(self, image, blocks):
        self._src_image = image
        self._blocks = blocks
        self._status = f"翻译中…（已识别 {len(blocks)} 块）"
        self._redraw()

    def _set_translations(self, items):
        self._items = items
        self._status = "完成"
        self._redraw()

    def _set_error(self, msg):
        self._items = []
        self._status = "出错"
        self._redraw(msg=msg)

    def _size_to_image(self, image):
        if self._sized or image is None:
            return
        sw, sh = image.size
        max_w, max_h = 520, 380
        scale = min(max_w / sw, max_h / sh, 1.0)
        w, h = int(sw * scale), int(sh * scale)
        # 整窗宽度按固定 66:34 比例计算（与 body 的 grid 列权重、以及『刚打开 / 文本模式』完全一致）：
        # canvas 占 0.66、右侧译文栏占 0.34。不再用被钳制的 side_w，
        # 否则比例会随截图尺寸漂移，导致『截取后框比例』和『初始框比例』对不上。
        side_w = int(round(w / 0.66)) - w
        if self.root:
            # 顶部工具栏约 44px，总高 = 画布高 h + 工具栏高，避免画布被工具栏挤小。
            # 关键：窗口宽/高不得低于最小尺寸（工具栏完整展示所需）。Tk 里程序化 geometry()
            # 会绕过 minsize 约束，若不钳制，小截图会把窗口缩到比工具栏还窄 → 按钮被裁切。
            win_w = max(self._min_w, w + side_w)
            win_h = max(self._min_h, h + 44)
            self.root.geometry(f"{win_w}x{win_h}")
        # 记下 canvas 的预期尺寸（body 第0列 weight=1，宽≈w；body 高≈h）。
        # 首帧 winfo_width() 可能还是 1，绘制时用它兜底，保证一打开就能画。
        self._canvas_w, self._canvas_h = w, h
        self._sized = True

    def _effective_canvas_size(self):
        """返回可用的 canvas 尺寸：优先真实尺寸，拿不到（首帧/未布局）用预期尺寸兜底。"""
        if self._canvas is not None:
            w = self._canvas.winfo_width()
            h = self._canvas.winfo_height()
            if w > 2 and h > 2:
                return w, h
        if self._canvas_w > 2 and self._canvas_h > 2:
            return self._canvas_w, self._canvas_h
        return 0, 0

    def _sync_side(self):
        """[已废弃] 右侧栏宽度现由 body 的 grid 列权重(66:34)自动分配，
        代码不再手动 config 任何控件宽度——这是彻底消除『改布局→事件→再改布局』抽动死循环的关键。
        保留为空方法仅为兼容，无任何副作用。"""
        return

    def _apply_fonts(self):
        """只在字号缩放系数真正变化时调用，统一设置右侧栏字体，避免每帧重排抖动。"""
        fs = max(9, int(12 * self._ui_scale))
        if self._title_label:
            self._title_label.config(font=("Microsoft YaHei", fs, "bold"))
        if self._status_label:
            self._status_label.config(font=("Microsoft YaHei", max(8, int(fs * 0.75))))
        if self._list_text:
            self._list_text.config(font=("Microsoft YaHei", fs))

    def _redraw(self, msg=None):
        """按当前 canvas 尺寸缩放背景图、画红框编号，并刷新译文栏。
        msg: 出错时的错误信息，传给 _render_list 显示在右侧栏。"""
        cw, ch = self._effective_canvas_size()
        if cw < 2 or ch < 2:
            # 连预期尺寸都没有（还没截图过），等 show_screenshot 设了尺寸再画
            return
        # 右侧栏宽度由 grid 列权重(66:34)自动分配，这里只读画布尺寸算字号缩放，绝不写布局。
        new_scale = max(0.55, min(1.15, cw / 820))
        if abs(new_scale - self._ui_scale) > 0.01:
            self._ui_scale = new_scale
            self._apply_fonts()
        if self._src_image is not None:
            self._draw_background()
        self._render_list(msg=msg)

    def _on_configure(self, event=None):
        """窗口尺寸变化时：只读画布尺寸算字号缩放（带阈值，只在变化明显时才改字体），
        右侧栏宽度由 grid 列权重(66:34)自动分配，代码不碰布局，彻底避免抽动死循环；
        整张图重绘用防抖合并，避免拖拽卡顿。"""
        cw = self._canvas.winfo_width() if self._canvas else 0
        if cw > 2:
            new_scale = max(0.55, min(1.15, cw / 820))
            if abs(new_scale - self._ui_scale) > 0.01:
                self._ui_scale = new_scale
                self._apply_fonts()
        if self.root is None:
            return
        if self._pending_redraw is not None:
            self.root.after_cancel(self._pending_redraw)
        self._pending_redraw = self.root.after(50, self._redraw)

    def _draw_background(self):
        cw, ch = self._effective_canvas_size()
        if cw < 2 or ch < 2:
            return
        iw, ih = self._src_image.size
        scale = min(cw / iw, ch / ih)   # 等比 fit，居中
        dw, dh = int(iw * scale), int(ih * scale)
        offx = (cw - dw) // 2
        offy = (ch - dh) // 2

        disp = self._src_image.copy().convert("RGB").resize((dw, dh))
        draw = ImageDraw.Draw(disp)
        try:
            num_font = ImageFont.truetype("msyh.ttc", max(14, int(22 * self._ui_scale)))
        except Exception:
            num_font = ImageFont.load_default()

        for b in self._blocks:
            bbox = b.get("bbox")
            if not bbox:
                continue
            xs = [p[0] * scale for p in bbox]
            ys = [p[1] * scale for p in bbox]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            draw.rectangle([x1, y1, x2, y2], outline=(226, 75, 74), width=max(2, int(3 * scale) + 1))
            idx = b.get("index", 0)
            draw.text((x1 + 2, max(0, y1 - 28)),
                      str(idx), fill=(226, 75, 74), font=num_font,
                      stroke_width=3, stroke_fill="white")

        # 加载中遮罩：在画面中央画半透明提示
        if self._status in ("识别中…", "翻译中…"):
            self._draw_loading_overlay(draw, dw, dh)

        self._photo = ImageTk.PhotoImage(disp)
        self._canvas.delete("all")
        self._canvas.create_image(offx, offy, anchor="nw", image=self._photo)

    def _draw_loading_overlay(self, draw, dw, dh):
        text = "识别中…" if self._status == "识别中…" else "翻译中…"
        try:
            f = ImageFont.truetype("msyh.ttc", max(20, int(30 * self._ui_scale)))
        except Exception:
            f = ImageFont.load_default()
        tw = draw.textlength(text, font=f)
        pad = 14
        bx1, by1 = dw // 2 - tw / 2 - pad, dh // 2 - 22
        bx2, by2 = dw // 2 + tw / 2 + pad, dh // 2 + 22
        try:
            draw.rounded_rectangle([bx1, by1, bx2, by2], radius=12, fill=(0, 0, 0, 160))
        except Exception:
            draw.rectangle([bx1, by1, bx2, by2], fill=(0, 0, 0, 160))
        draw.text((dw // 2 - tw / 2, dh // 2 - 12), text,
                  fill=(255, 255, 255), font=f)

    def _render_list(self, msg: str = None):
        # 文本翻译模式下走独立渲染路径，与截图模式（红框+编号）完全隔离
        if self._mode == "text":
            self._render_text_list(msg=msg)
            return
        # 状态文字每帧更新（轻量，不改 font 以避免重排抖动；字体由 _apply_fonts 负责）
        if self._status_label:
            self._status_label.config(text=self._status)
        self._list_text.config(state="normal")
        self._list_text.delete("1.0", "end")

        if msg:
            self._list_text.insert("1.0", f"出错了：\n{msg}\n\n请检查网络 / API Key，或改用 ocr 模式。")
        elif self._status == "识别中…":
            self._list_text.insert("1.0", "正在识别屏幕文字…")
        elif self._status.startswith("翻译中"):
            self._list_text.insert("1.0", f"已识别 {len(self._blocks)} 块文字，正在翻译…")
        elif self._status.startswith("已截取"):
            self._list_text.insert("1.0",
                "已截取当前页面（左侧预览）。\n满意就点「翻译当前页面」出译文；\n"
                "不满意可再点「截取当前页面」重新截取覆盖。")
        elif not self._items:
            self._list_text.insert("1.0", "（没有识别到任何文字）")
        else:
            for i, item in enumerate(self._items, 1):
                orig = item.get("orig", "")
                trans = item.get("trans", "") or "（翻译失败）"
                desc = item.get("desc", "")
                self._list_text.insert("end", f"{i}. {orig} → {trans}\n")
                if desc:
                    self._list_text.insert("end", f"    {desc}\n")

        self._list_text.config(state="disabled")

    def _on_close(self):
        """点 ×：交给外部 on_close 回调决定行为（隐藏 or 退出）。
        仅『独立模式』(自建 Tk 根) 才在此兜底 quit/destroy 根窗口；
        依附模式下根由外部统一管理，绝不在此销毁（否则会关掉悬浮球）。"""
        try:
            if callable(self.on_close):
                self.on_close()
        finally:
            if self._standalone and self.root is not None:
                try:
                    self.root.quit()
                except Exception:
                    pass
                try:
                    self.root.destroy()
                except Exception:
                    pass

    def show(self):
        if self.root:
            self.root.after(0, self.root.deiconify)

    def hide(self):
        if self.root:
            self.root.withdraw()

    def toggle(self):
        if self.root is None:
            return
        if self.root.winfo_viewable():
            self.hide()
        else:
            self.show()
