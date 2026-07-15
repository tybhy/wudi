"""控制器：把热键、截图、OCR、翻译、面板串起来。

用法：
    ctrl = TranslatorController()
    ctrl.start()        # 注册热键 + 显示面板（按热键自动翻译刷新）
    ctrl.trigger()      # 手动触发一次（测试用）
    ctrl.stop()         # 注销热键

设计要点：
  - 面板在独立线程跑 tkinter 主循环
  - 热键回调里只起一个工作线程做「截图+OCR+翻译」重活，避免阻塞键盘线程
  - 翻译完通过 panel.update_result（内部 root.after 切回 UI 线程）刷新
"""

import os
import signal
import sys
import ctypes
import threading
import time
from typing import List

from .panel import TranslatorPanel
from . import pipeline
from .hotkey import register_hotkey, unregister, unhook_all
import keyboard  # 全局键盘钩子（退出热键 Ctrl+Shift+Q 用，不受 Tk 吞信号影响）


DEFAULT_HOTKEY = "ctrl+shift+t"


def _get_monitor_rect(hwnd):
    """用 Windows API MonitorFromWindow 取『窗口所在显示器』的工作区矩形。
    返回 (x, y, w, h) 或 None（非 Windows / 失败时）。工作区已排除任务栏，适合边界钳制。

    这是区分主屏/副屏边界的唯一可靠方式——tkinter 的 winfo_screenx 在 Win 多屏下
    不可靠（副屏窗口常返回主屏原点），winfo_vroot* 只能拿『合并虚拟桌面』无法区分单块屏。
    """
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.MonitorFromWindow.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.DWORD]
        user32.GetMonitorInfoW.restype = ctypes.wintypes.BOOL
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return None

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.wintypes.DWORD), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", ctypes.wintypes.DWORD)]

        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        r = mi.rcWork
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:
        return None


class TranslatorController:
    def __init__(self, hotkey: str = DEFAULT_HOTKEY, langs: List[str] = None,
                 mode: str = "ocr", mock: bool = False):
        self.hotkey = hotkey
        self.langs = langs or ["en"]
        self.mode = mode            # "ocr" 或 "vision"
        self._mock = mock
        self.panel = TranslatorPanel()
        self._hotkey_handle = None
        self._busy = False
        self._captured = None       # 已截取的页面（供「翻译当前页面」复用，None=未截取）
        self.ball = None            # 悬浮球（run_with_ball 时创建）
        self._root = None           # 统一 Tk 根（run_with_ball 时创建）
        self._ball_pos = None       # 球的权威位置（球↔面板刚体联动的唯一真源）
        self._panel_last = None     # 面板上一帧真实位置（算位移用，不反算坐标）
        self._panel_last_size = (520, 380)  # 面板上一帧尺寸（尺寸变化=内容缩放，不联动球）
        self._panel_side = "right"  # 面板贴在球的哪一侧（left/right）
        self._syncing = False       # 程序化移动对方窗口时的死循环抑制标志
        self._ball_hidden = False   # 截图时球是否被临时移出屏幕
        self._tray = None            # 系统托盘图标（pystray.Icon，独立线程运行；None=未启用）
        self._fs_hidden = False      # 因『前台全屏应用』而自动隐藏球（与用户手动收托盘 _ball_hidden 区分）
        self._fs_watch_on = False    # 全屏监视轮询是否已启动（防重复注册）
        self._cards = []             # 当前打开的设置/关于等小卡片窗口（用于暂停吸边判定）

    def start(self):
        self.panel.run()                       # 启动面板线程
        self.panel.on_capture = self._on_capture
        self.panel.on_translate = self._on_translate
        self._hotkey_handle = register_hotkey(self.hotkey, self._on_hotkey)
        print(f"[翻译] 已启动，按 {self.hotkey} 触发翻译（右键球 或 Ctrl+Shift+Q 退出）")

    def _on_hotkey(self):
        # 键盘回调线程：起工作线程做重活，避免阻塞
        if self._busy:
            return
        # 球正藏在托盘里时，热键先把它唤回（键盘兜底通道：万一托盘点不到也能唤回）
        if getattr(self, "_ball_hidden", False):
            self._root.after(0, self._show_from_tray)
        threading.Thread(target=self._do_translate, daemon=True).start()

    def trigger(self):
        self._do_translate()

    def _run_translation_stages(self, image):
        """执行视觉检测/OCR → 翻译 → 展示译文的公共流程，被 _do_translate 与 _do_translate2 共用。"""
        if self.mode == "vision":
            blocks, items = pipeline.vision_stage(image, self.langs, mock=self._mock)
            if not items and not self._mock:
                # 视觉模型返回空结果：截图中没有外语文字，或者 API/模型出了问题
                print("[翻译·视觉] 模型返回空结果——可能截图中没有外语文字，或者模型不支持图片")
            self.panel.show_loading(image, blocks)
            self.panel.set_translations(items)
        else:
            blocks = pipeline.ocr_screen(image, self.langs, mock=self._mock)
            self.panel.show_loading(image, blocks)
            if self._mock:
                items = pipeline.mock_items()
            else:
                items = pipeline.translate_blocks(blocks, stream=False)
            self.panel.set_translations(items)
        self.panel.show()

    def _do_translate(self):
        self._busy = True
        try:
            # 阶段1：截图前先隐藏球+浮窗，避免被自己拍进截图
            self._hide_ui()
            image = pipeline.capture_screen(mock=self._mock)
            self._captured = image
            self._show_ball_only()
            self.panel.show_screenshot(image)

            self._run_translation_stages(image)
        except Exception as e:
            print(f"[翻译] 出错：{e}")
            self.panel.set_error(str(e))
        finally:
            self._busy = False

    # ------------------------------------------------------------------
    # 悬浮球模式：点球弹窗 / 截取预览 / 翻译（复用已截取页面）
    # ------------------------------------------------------------------

    def _ensure_ball_visible(self):
        """兜底：强制把悬浮球重新亮出来（取消隐藏+置顶+满不透明度）。
        用于『点球弹浮窗』之后——杜绝任何 Tk 焦点/置顶切换/WM 重排把球连带弄没。
        """
        if self.ball is not None and self.ball.win is not None:
            try:
                self.ball.win.deiconify()
                self.ball.win.lift()
                self.ball.win.attributes("-alpha", 0.9)
            except Exception:
                pass

    def _open_panel(self):
        """点悬浮球：弹出或收起操作弹窗（不触发翻译）。弹窗贴在球旁边。"""
        if self.panel.root is not None and self.panel.root.winfo_viewable():
            self.panel.hide()
            # 收起浮窗后也确认球可见，防任何意外隐藏
            self._ensure_ball_visible()
            return
        if self.ball is not None and self.ball.win is not None:
            bx = self.ball.win.winfo_x()
            by = self.ball.win.winfo_y()
            # 按球在当前所在屏幕的相对位置决定贴左/贴右（靠左→右、靠右→左、中间保持上次）
            self._panel_side = self._decide_side(bx)
            self._ball_pos = (bx, by)
            self._place_panel_rigid(bx, by)   # 刚性贴球；内部按球所在屏工作区钳制
        self.panel.show()
        # 保险：浮窗显示【之后】再把球重新亮出来。用 after(0) 确保在 panel.deiconify
        # 执行完毕之后才跑——这样即使 WM 在浮窗弹出时把球连带隐藏，这里也能立刻救回来，
        # 多重点击也稳定（球始终在场）。
        if self.ball is not None and self.ball.win is not None:
            self.ball.win.after(0, self._ensure_ball_visible)

    def _begin_sync(self):
        """开启同步抑制：程序化移动『另一个窗口』前调用，避免它的 <Configure>
        回调反过来又移动本窗口，形成死循环/抖动。抑制标志在事件处理完、进入
        idle 时由 after_idle 清除（此时由本次移动产生的 <Configure> 已处理完）。"""
        self._syncing = True
        try:
            self._root.after_idle(self._end_sync)
        except Exception:
            self._syncing = False

    def _end_sync(self):
        self._syncing = False

    def _on_ball_move(self, x, y):
        """球被拖动时回调：更新『球的权威位置』为(x,y)；若操作弹窗正显示，
        则把面板刚性重贴到球旁边（球带着窗走，固定 _panel_side 一侧）。

        本回调不检查 _syncing——_syncing 只用于抑制『我们程序化移动面板』后面板自身
        弹出的 <Configure> 反向回调，绝不抑制真实的球拖动。球拖动时面板每帧都该跟随，
        所以这里始终执行。球本身没有 <Configure> 绑定，移动球不会反向触发本回调，
        因此球→面板这向来天成无死循环，靠 _syncing 抑制面板那一侧的反弹即可。"""
        self._ball_pos = (x, y)
        if self.panel.root is not None and self.panel.root.winfo_viewable():
            self._place_panel_rigid(x, y)

    def _on_panel_move(self, event=None):
        """弹窗 <Configure> 回调（系统标题栏拖动 / 内容缩放都会触发）。

        方案 A·刚体平移：
          - 尺寸变化（pw,ph 与上一帧不同）→ 判定为「内容缩放」而非用户拖动，
            只把面板刚性重贴回球旁边，**绝不移动球**（彻底消除『点翻译球往左跳』）。
          - 尺寸未变、位置变了 → 判定为「用户拖动面板」：算面板这一帧相对上一帧的
            位移(dx,dy)，让球按『相同位移』平移（整组刚体移动），**不反算坐标**，
            从根上杜绝自激环。
          - 球正在截图时被临时移到屏外（geometry +-9999+-9999）：此间任何面板变化
            都不联动，避免面板被带飞。
        """
        if event is not None and event.widget is not self.panel.root:
            return  # 只关心弹窗根自身的 Configure（忽略子控件冒泡）
        if getattr(self, "_syncing", False):
            return
        if self.ball is None or self.ball.win is None:
            return
        if self.panel.root is None or not self.panel.root.winfo_viewable():
            return
        # 球正被临时移出屏幕做截图：此间不联动，避免面板被带飞
        bx = self.ball.win.winfo_x()
        by = self.ball.win.winfo_y()
        if self._ball_pos is None:
            self._ball_pos = (bx, by)
        if bx < -9000 or by < -9000:
            return
        try:
            px = self.panel.root.winfo_x()
            py = self.panel.root.winfo_y()
            pw = self.panel.root.winfo_width()
            ph = self.panel.root.winfo_height()
        except Exception:
            return
        last = self._panel_last
        last_size = self._panel_last_size
        if last is None:
            # 还没建立基准（应是程序化定位时漏记了），以当前为基准，本次不动球
            self._panel_last = (px, py)
            self._panel_last_size = (pw, ph)
            return
        if (pw, ph) != last_size:
            # 内容缩放（如翻译后变宽/变高）：不移动球，只把面板重贴回球旁；
            # redecide=False → 保持当前贴侧，避免翻译后面板突然翻到另一侧
            self._place_panel_rigid(self._ball_pos[0], self._ball_pos[1], redecide=False)
            return
        dx = px - last[0]
        dy = py - last[1]
        # 单帧位移异常大（>屏幕宽/3，如 WM 初次把窗口从默认位瞬移到目标位、或 resize 抖动）
        # → 判为异常，只更新基准、绝不移动球，杜绝『球飞半屏』。正常拖一帧远小于此阈值。
        max_d = (self.ball.win.winfo_vrootwidth() // 3) or 500
        if abs(dx) > max_d or abs(dy) > max_d:
            self._panel_last = (px, py)
            return
        self._panel_last = (px, py)
        if abs(dx) <= 1 and abs(dy) <= 1:
            return  # 微小抖动忽略，避免球被带得发抖
        # 用户拖动面板：整组（球+面板）按相同位移平移——刚体平移，绝不反算坐标
        self._move_ball_to(self._ball_pos[0] + dx, self._ball_pos[1] + dy)

    def _ball_screen(self):
        """返回『球所在显示器』的工作区范围 (mx, my, mw, mh)，用于侧别判断与边界钳制。

        优先用 Windows API MonitorFromWindow（精确区分主屏/副屏边界，这是判断『球靠左/
        靠右』的前提）；失败（非 Win / API 异常）时退回 winfo_vroot*（合并虚拟桌面，
        至少保证弹窗不回主屏）；再失败退回主屏 (0,0,w,h)。
        """
        win = self.ball.win
        try:
            hwnd = win.winfo_id()
            rect = _get_monitor_rect(hwnd)
            if rect:
                return rect
        except Exception:
            pass
        # 退回『虚拟桌面』整体范围（非 Windows 或 API 失败时仍能保证弹窗不回主屏）
        try:
            vx0 = int(win.winfo_vrootx())
            vy0 = int(win.winfo_vrooty())
            vw = int(win.winfo_vrootwidth())
            vh = int(win.winfo_vrootheight())
            if vw > 0 and vh > 0:
                return vx0, vy0, vw, vh
        except Exception:
            pass
        return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()

    def _decide_side(self, bx):
        """根据球在『当前所在屏幕』的相对位置决定弹窗贴左还是贴右，带迟滞阈值。

        球中心在当前屏左 30% 内 → right（球太靠左，弹窗放右侧）；
        球中心在当前屏右 30% 内 → left（球太靠右，弹窗放左侧）；
        中间 40% 区域 → 保持上次的 _panel_side（『移到中间按移动前方向』）。
        迟滞设计避免球在屏中线附近抖动时弹窗左右乱翻。"""
        mx, my, mw, mh = self._ball_screen()
        if mw <= 0:
            return getattr(self, "_panel_side", "right")
        local_cx = (bx - mx) + self.ball.size / 2   # 球中心在当前屏的局部 x
        if local_cx < mw * 0.30:
            return "right"
        if local_cx > mw * 0.70:
            return "left"
        return getattr(self, "_panel_side", "right")  # 中间：保持上次方向

    def _place_panel_rigid(self, bx, by, redecide=True):
        """把面板刚性贴在球旁边，并『以期望位置』记面板基准。

        redecide=True（球移动时）→ 调 _decide_side 按球在当前屏位置重新判断贴左/贴右
        （球明显靠左翻右侧、明显靠右翻左侧、中间保持上次）；redecide=False（面板内容
        缩放时，如翻译后变宽）→ 保持当前 _panel_side，只重贴不翻边，避免翻译后面板突然
        翻到另一侧。

        关键：基准用 set_position_near 返回的目标坐标，而不是读窗口实际坐标——
        Tk 的 geometry 移动是异步的，set_position_near 之后同步读 winfo_x() 拿到的是
        旧坐标（默认/左上位），据此算位移会把球瞬移大半屏。以目标为基准则无论 WM 何时
        真正移动，稳定后位置==基准、位移为 0，从根上消除『点球/弹窗后球飞走』。
        用 _begin_sync 抑制这次程序化移动引发的反向 <Configure>，避免把球带偏。"""
        if redecide:
            self._panel_side = self._decide_side(bx)
        side = getattr(self, "_panel_side", "right")
        self._begin_sync()
        # 用球所在显示器的工作区做边界钳制（主屏/副屏各自独立）
        sx0, sy0, sw, sh = self._ball_screen()
        tx, ty = self.panel.set_position_near(bx, by, self.ball.size, side,
                                              screen=(sx0, sy0, sw, sh))
        self._panel_last = (tx, ty)
        try:
            self._panel_last_size = (self.panel.root.winfo_width(),
                                     self.panel.root.winfo_height())
        except Exception:
            self._panel_last_size = None

    def _move_ball_to(self, bx, by):
        """程序化移动球到(bx,by)，并更新权威位置。球没有 <Configure> 绑定，
        移动球不会反向触发面板回调，因此本函数不设置 _syncing。
        位置按『多显示器』边界钳制（允许跨屏，但防止球被联动带出所有屏丢失）。"""
        bx, by = self.ball.clamp_to_visible(bx, by)
        self._ball_pos = (bx, by)
        try:
            self.ball.win.geometry(f"+{bx}+{by}")
        except Exception:
            pass

    def _hide_ui(self):
        """截图前把球移到屏幕外（保留可右键退出），并隐藏浮窗，避免被自己拍进截图；稍等让隐藏生效。"""
        if self.ball is not None and self.ball.win is not None:
            try:
                # 记住当前位置，截图后移回；移到屏幕外而非 withdraw，保证卡住时仍能右键退出
                self._ball_rest = (self.ball.win.winfo_x(), self.ball.win.winfo_y())
                self.ball.win.geometry("+-9999+-9999")
                self._ball_hidden = True
            except Exception:
                try:
                    self.ball.win.withdraw()
                except Exception:
                    pass
        if self.panel is not None and self.panel.root is not None:
            self.panel.root.after(0, self.panel.hide)
        time.sleep(0.25)

    def _show_ball_only(self):
        """截图结束后把悬浮球移回原位（浮窗由各自的 show() 管理）。
        球归位后若面板正显示，则把它刚性重贴回球旁边（保持从球衍生的观感，且不动球）。"""
        if self.ball is not None and self.ball.win is not None:
            if getattr(self, "_ball_hidden", False):
                rest = getattr(self, "_ball_rest", None)
                if rest is not None and rest[0] is not None:
                    rx, ry = rest
                    self.ball.win.after(0, lambda: self._restore_ball(rx, ry))
                else:
                    self._ball_hidden = False
                    self.ball.win.after(0, self.ball.win.deiconify)
            else:
                self.ball.win.after(0, self.ball.win.deiconify)

    def _restore_ball(self, rx, ry):
        """把球移回原位，并更新权威位置；若面板正显示，把它刚性重贴回球旁边。
        本函数只在『截图后归位』时调用，绝不会在普通拖动中被触发，因此不会造成球乱跳。"""
        try:
            self.ball.win.geometry(f"+{rx}+{ry}")
        except Exception:
            pass
        self._ball_pos = (rx, ry)
        self._ball_hidden = False
        if self.panel.root is not None and self.panel.root.winfo_viewable():
            self._place_panel_rigid(rx, ry)

    def _on_capture(self):
        if self._busy:
            return
        threading.Thread(target=self._do_capture, daemon=True).start()

    def _do_capture(self):
        """「截取当前页面」：截图并放进左侧预览；可重复截取覆盖。
        传入球的原始位置，让截图函数截取球所在的那块显示器（双屏下不总是截主屏）。"""
        self._busy = True
        try:
            self._hide_ui()
            # _ball_rest 是球移到屏外前的真实坐标，用它决定截哪块屏
            ball_pos = getattr(self, '_ball_rest', None)
            image = pipeline.capture_screen(mock=self._mock, ball_pos=ball_pos)
            self._captured = image
            self.panel.show_capture_preview(image)
            self.panel.show()
        except Exception as e:
            print(f"[翻译] 截取出错：{e}")
            self.panel.set_error(str(e))
            self.panel.show()
        finally:
            self._show_ball_only()
            self._busy = False

    def _on_translate(self):
        if self._busy:
            return
        threading.Thread(target=self._do_translate2, daemon=True).start()

    def _do_translate2(self):
        """「翻译当前页面」：有已截取页面就翻译它，没有就先截取再翻译。
        截图时传入球的原始位置，让截图函数截取球所在的那块显示器（双屏下不总是截主屏）。"""
        self._busy = True
        try:
            image = self._captured
            if image is None:
                self._hide_ui()
                ball_pos = getattr(self, '_ball_rest', None)
                image = pipeline.capture_screen(mock=self._mock, ball_pos=ball_pos)
                self._captured = image
                self.panel.show_capture_preview(image)
            self._show_ball_only()   # 先把球移回原位（截图分支用），再展示结果；展示期间的 Configure 已被 _syncing 抑制
            self._run_translation_stages(image)
        except Exception as e:
            print(f"[翻译] 出错：{e}")
            self.panel.set_error(str(e))
            self.panel.show()
        finally:
            self._show_ball_only()
            self._busy = False

    def stop(self):
        if self._hotkey_handle:
            unregister(self._hotkey_handle)
        if getattr(self, "_quit_handle", None):
            try:
                keyboard.remove_hotkey(self._quit_handle)
            except Exception:
                pass
            self._quit_handle = None

    # ------------------------------------------------------------------
    # Ctrl+C 直接关闭：终端按下 Ctrl+C → SIGINT → 干净退出整个插件
    # ------------------------------------------------------------------

    def _install_signal_handlers(self):
        """在主线程注册 SIGINT（Ctrl+C）。

        注意：signal 只能在主线程注册，run_with_ball / run_sync 都在 __main__ 主线程调用，OK。
        用 after(0,...) 把退出切回 Tcl 事件循环，避免在信号上下文里直接碰 tkinter 导致崩溃。
        """
        try:
            signal.signal(signal.SIGINT, self._on_sigint)
        except (ValueError, OSError):
            # 非主线程（极少见）降级：忽略，靠右键球退出
            pass

    def _on_sigint(self, signum, frame):
        if self._root is not None:
            try:
                self._root.after(0, self._exit_app)
            except Exception:
                self._exit_app()
        else:
            self._exit_app()

    def _request_exit(self):
        """退出热键（Ctrl+Shift+Q）回调：在 keyboard 后台线程触发，需切回主线程操作 tkinter。"""
        if self._root is not None:
            try:
                self._root.after(0, self._exit_app)
                return
            except Exception:
                pass
        self._exit_app()

    def _hard_exit(self):
        """兜底：万一 tkinter 销毁卡住，强制结束进程（不让旧进程残留卡屏）。"""
        try:
            os._exit(0)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 系统托盘：译球可收进任务栏右下角折叠箭头，后台常驻、随时唤回
    # ------------------------------------------------------------------

    def _start_tray(self):
        """启动系统托盘图标（独立 daemon 线程跑 pystray 消息循环）。

        失败不影响主功能（只是没有托盘图标）。托盘回调在 pystray 线程触发，
        这里统一用 root.after(0, ...) 切回 tkinter 主线程操作控件。
        """
        try:
            from .tray import create_tray_icon
            import threading
            import time
            icon = create_tray_icon(
                on_show=lambda: self._root.after(0, self._show_from_tray),
                on_exit=lambda: self._root.after(0, self._exit_app),
                on_settings=lambda: self._root.after(0, self._open_settings),
                on_about=lambda: self._root.after(0, self._open_about),
                on_text=lambda: self._root.after(0, self._open_text_translate),
            )
            self._tray = icon
            # 必须非主线程跑，否则阻塞 tkinter 主循环
            t = threading.Thread(target=icon.run, daemon=True)
            t.start()
            # 等 pystray 真正完成 _initialize（内部置 _started 事件）再判断，
            # 避免图标还没注册、self._tray 已非 None 却实际没显示 —— 那样隐藏球后无法唤回
            started = getattr(icon, "_started", None)
            if hasattr(started, "wait"):
                started.wait(timeout=3)
            for _ in range(20):
                if getattr(icon, "visible", False):
                    break
                time.sleep(0.05)
            if getattr(icon, "visible", False):
                print("[翻译] 托盘图标已启动（任务栏右下角折叠箭头里可找到）")
            else:
                print("[翻译] ⚠ 托盘图标未能显示（当前环境限制）；球隐藏后可用 Ctrl+Shift+T 唤回，或右键球退出")
        except Exception as e:
            self._tray = None
            print(f"[翻译] 托盘图标启动失败（不影响译球主功能）：{e}")

    # ---- 球位置持久化 / 设置 / 关于 -----------------------------------
    def _save_ball_pos(self, x, y):
        """拖动结束后把球位置写入数据库，下次启动恢复。"""
        try:
            import database
            database.set_setting("ball_x", str(int(x)))
            database.set_setting("ball_y", str(int(y)))
        except Exception:
            pass

    def _restore_ball_pos(self):
        """启动时读取已保存的球位置并应用（经多屏钳制，防越界/丢球）。"""
        try:
            import database
            sx = database.get_setting("ball_x")
            sy = database.get_setting("ball_y")
            if sx is None or sy is None:
                return
            x, y = self.ball.clamp_to_visible(int(sx), int(sy))
            self.ball.win.geometry(f"+{x}+{y}")
            self._ball_pos = (x, y)
        except Exception:
            pass

    def _apply_saved_settings(self):
        """启动时应用已保存的设置（吸边开关、置顶、识别语言等即时生效项）。"""
        try:
            import database
            edge = database.get_setting("ball_edge", "off") == "on"
            self.ball.set_edge_enabled(edge)
            top = database.get_setting("ball_topmost", "on") == "on"
            self.ball.win.attributes("-topmost", top)
            lang = database.get_setting("ball_lang", "en")
            if lang:
                self.langs = [lang]
        except Exception:
            pass

    def _place_near_ball(self, win, w, h):
        """把设置/关于等小卡片贴在悬浮球旁边（与翻译浮窗一致的『从球衍生』观感），
        并按球所在屏幕的工作区钳制，避免卡片被甩到屏外/副屏错位。"""
        try:
            bx = self.ball.win.winfo_x()
            by = self.ball.win.winfo_y()
        except Exception:
            return
        side = self._decide_side(bx)
        sx0, sy0, sw, sh = self._ball_screen()
        gap = 8
        x = bx + self.ball.size + gap if side == "right" else bx - w - gap
        y = by
        if x < sx0:
            x = sx0
        if y < sy0:
            y = sy0
        if x + w > sx0 + sw:
            x = max(sx0, sx0 + sw - w)
        if y + h > sy0 + sh:
            y = max(sy0, sy0 + sh - h)
        try:
            win.geometry(f"+{x}+{y}")
        except Exception:
            pass

    def _overlay_active(self):
        """当前是否有『翻译浮窗 / 设置 / 关于』等卡片处于打开状态。

        供悬浮球判断是否暂停吸边：这些窗口开着时，用户鼠标必然要离开球去操作它们，
        若照旧『离开 2 秒自动收起』会把球收走、打断操作。返回 True 即让球暂不收起。"""
        try:
            if (self.panel is not None and self.panel.root is not None
                    and self.panel.root.winfo_viewable()):
                return True
        except Exception:
            pass
        # 清理已关闭的卡片，只保留仍存活的；有存活卡片即视为活动
        alive = []
        for w in getattr(self, "_cards", []):
            try:
                if w is not None and w.winfo_exists():
                    alive.append(w)
            except Exception:
                pass
        self._cards = alive
        return len(alive) > 0

    def _open_settings(self):
        """弹出设置卡片（贴着悬浮球，不再居中弹窗）。吸边/置顶即时生效；球大小下次启动生效。"""
        import tkinter as tk
        import database
        try:
            root = self._root
            win = tk.Toplevel(root)
            win.title("翻译球设置")
            win.attributes("-topmost", True)
            win.configure(bg="#fbfaf7")
            win.grab_set()  # 模态：聚焦此窗口（球暂时不可交互，关闭后恢复）
            self._cards.append(win)  # 登记：卡片开着时球暂停吸边

            tk.Label(win, text="翻译球设置", bg="#fbfaf7", fg="#00897B",
                     font=("Microsoft YaHei", 14, "bold")).pack(pady=10)

            edge_var = tk.BooleanVar(value=database.get_setting("ball_edge", "off") == "on")
            tk.Checkbutton(win, text="鼠标离开后自动收起到屏幕边缘",
                           variable=edge_var, bg="#fbfaf7",
                           font=("Microsoft YaHei", 11)).pack(anchor="w", padx=20, pady=4)

            top_var = tk.BooleanVar(value=database.get_setting("ball_topmost", "on") == "on")
            tk.Checkbutton(win, text="始终置顶显示",
                           variable=top_var, bg="#fbfaf7",
                           font=("Microsoft YaHei", 11)).pack(anchor="w", padx=20, pady=4)

            # 识别语言：下拉选择（默认英语），点框即改、即时生效
            lang_options = [("en", "英语"), ("ja", "日语"), ("ko", "韩语"),
                            ("ch_sim", "中文(简体)"), ("ch_tra", "中文(繁体)"),
                            ("fr", "法语"), ("de", "德语"), ("es", "西班牙语"), ("ru", "俄语")]
            name_to_code = {n: c for c, n in lang_options}
            current = database.get_setting("ball_lang", "en")
            lang_var = tk.StringVar(value=name_to_code.get(current, "英语"))
            frm = tk.Frame(win, bg="#fbfaf7")
            frm.pack(anchor="w", padx=20, pady=4, fill="x")
            tk.Label(frm, text="识别语言：", bg="#fbfaf7",
                     font=("Microsoft YaHei", 11)).pack(side="left")
            om = tk.OptionMenu(frm, lang_var, *[n for _, n in lang_options])
            om.config(bg="#00BFA5", fg="white", activebackground="#009e8a",
                      font=("Microsoft YaHei", 11), relief="flat", highlightthickness=0)
            om["menu"].config(bg="#fbfaf7", fg="#333333", font=("Microsoft YaHei", 11))
            om.pack(side="left", padx=6)

            size_var = tk.StringVar(value=database.get_setting("ball_size", str(self.ball.size)))
            frm2 = tk.Frame(win, bg="#fbfaf7")
            frm2.pack(anchor="w", padx=20, pady=4, fill="x")
            tk.Label(frm2, text="球大小(下次启动生效):", bg="#fbfaf7",
                     font=("Microsoft YaHei", 11)).pack(side="left")
            tk.Entry(frm2, textvariable=size_var, width=6,
                     font=("Microsoft YaHei", 11)).pack(side="left", padx=6)

            def _save():
                try:
                    database.set_setting("ball_edge", "on" if edge_var.get() else "off")
                    top = top_var.get()
                    database.set_setting("ball_topmost", "on" if top else "off")
                    code = name_to_code.get(lang_var.get(), "en")
                    database.set_setting("ball_lang", code)
                    self.langs = [code]          # 即时生效（下次翻译即按新语言识别）
                    sz = int(size_var.get())
                    if 36 <= sz <= 96:
                        database.set_setting("ball_size", str(sz))
                    # 即时生效项
                    self.ball.set_edge_enabled(edge_var.get())
                    self.ball.win.attributes("-topmost", top)
                except Exception:
                    pass
                win.destroy()

            tk.Button(win, text="保存", bg="#00BFA5", fg="white",
                      activebackground="#009e8a", relief="flat",
                      font=("Microsoft YaHei", 11, "bold"),
                      command=_save).pack(pady=12)
            # 布局算完再贴球定位（先 update 拿到真实尺寸）
            win.update_idletasks()
            self._place_near_ball(win, win.winfo_width(), win.winfo_height())
        except Exception as e:
            print(f"[翻译] 打开设置失败：{e}")

    def _open_about(self):
        """弹出关于卡片（贴着悬浮球，不再居中弹窗）。文字用 wraplength 自动换行，避免被窗口截掉。"""
        import tkinter as tk
        try:
            root = self._root
            win = tk.Toplevel(root)
            win.title("关于 · 翻译悬浮球")
            win.attributes("-topmost", True)
            win.configure(bg="#fbfaf7")
            win.grab_set()
            self._cards.append(win)  # 登记：卡片开着时球暂停吸边
            tk.Label(win, text="无敌AI · 翻译悬浮球", bg="#fbfaf7", fg="#00897B",
                     font=("Microsoft YaHei", 15, "bold")).pack(pady=14)
            info = ("点球 或 Ctrl+Shift+T：翻译当前屏幕\n"
                    "右键球：隐藏到托盘 / 设置 / 退出\n"
                    "Ctrl+Shift+Q：退出插件\n"
                    "拖动球：移动位置（会自动记忆）\n\n"
                    "截图识别 + 逐条翻译，常驻桌面的轻量翻译工具。")
            tk.Label(win, text=info, bg="#fbfaf7", fg="#333333",
                     font=("Microsoft YaHei", 11), justify="left",
                     wraplength=290, anchor="w").pack(padx=18, fill="x")
            tk.Button(win, text="知道了", bg="#00BFA5", fg="white",
                      activebackground="#009e8a", relief="flat",
                      font=("Microsoft YaHei", 11, "bold"),
                      command=win.destroy).pack(pady=12)
            win.update_idletasks()
            self._place_near_ball(win, win.winfo_width(), win.winfo_height())
        except Exception as e:
            print(f"[翻译] 打开关于失败：{e}")

    def _open_text_translate(self):
        """从球右键菜单 / 托盘『文本翻译』进入：显示翻译浮窗并切到文本翻译模式
        （与截图翻译共用同一个浮窗，不再单独弹窗）。"""
        try:
            self._show_panel_near_ball()
            self.panel.set_mode_text()
        except Exception as e:
            print(f"[翻译] 打开文本翻译失败：{e}")

    def _show_panel_near_ball(self):
        """确保翻译浮窗显示并贴球定位（不 toggle，避免已显示时反而收起）。"""
        if self.panel.root is None:
            return
        if self.panel.root.winfo_viewable():
            return
        if self.ball is not None and self.ball.win is not None:
            bx = self.ball.win.winfo_x()
            by = self.ball.win.winfo_y()
            self._panel_side = self._decide_side(bx)
            self._ball_pos = (bx, by)
            self._place_panel_rigid(bx, by)
        self.panel.show()
        if self.ball is not None and self.ball.win is not None:
            self.ball.win.after(0, self._ensure_ball_visible)

    def _on_text_translate(self, text: str):
        """浮窗文本翻译：后台线程调 translate_text，结果经 panel.set_text_result 回填。"""
        def _work():
            try:
                if self._mock:
                    import time as _t
                    _t.sleep(0.3)
                    result = "（mock 模式，未调用真实翻译）\n" + text
                else:
                    from .translate import translate_text
                    result = translate_text(text)
            except Exception as ex:
                result = f"[翻译失败] {ex}"
            try:
                self.panel.set_text_result(result)
            except Exception:
                pass
        threading.Thread(target=_work, daemon=True).start()

    # ---- 前台全屏检测：全屏应用（游戏/视频/PPT放映）在前时自动隐藏球，避免闪烁 ----
    def _is_fullscreen_foreground(self):
        """判断当前前台窗口是否『全屏独占』（覆盖整块显示器）。

        置顶悬浮球(-topmost)与全屏独占应用会反复争抢 z-order → 界面闪烁。
        检测到全屏时把球临时藏起来即可根治闪烁。仅 Windows 有效；其他平台恒 False。
        判据：前台窗口矩形 ≈ 其所在显示器的完整矩形(rcMonitor，含任务栏区)。
        排除桌面(Progman/WorkerW)与最大化窗口（最大化只到工作区 rcWork，不等于 rcMonitor）。

        重要（高 DPI 屏必现 bug）：进程设了 SetProcessDpiAwareness 后，GetWindowRect
        返回『物理像素』，而 GetMonitorInfo 的 rcMonitor 始终是『逻辑像素』。125%/150% 缩放下
        两者差一个缩放因子，直接比较会永远不相等 → 检测恒 False → 球不被隐藏、继续闪烁。
        故这里用显示器 effective DPI 把二者换算到同一坐标系再比较（逻辑比较 + 物理比较取或，
        覆盖两种坐标系假设），彻底修掉高 DPI 屏的『全屏检测失效』。"""
        if sys.platform != "win32":
            return False
        try:
            user32 = ctypes.windll.user32
            try:
                shcore = ctypes.windll.shcore
            except Exception:
                shcore = None

            class _RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                            ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

            user32.GetForegroundWindow.restype = ctypes.c_void_p
            fg = user32.GetForegroundWindow()
            if not fg:
                return False
            # 排除桌面 shell：在桌面最前时不该把球藏掉
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            user32.GetClassNameW(ctypes.c_void_p(fg), buf, 256)
            if buf.value in ("Progman", "WorkerW"):
                return False
            # 排除自身窗口（球/根/浮窗），避免误判
            try:
                own = set()
                for w in (getattr(self.ball, "win", None), self._root,
                          getattr(self.panel, "root", None)):
                    if w is not None:
                        own.add(int(w.winfo_id()))
                if int(fg) in own:
                    return False
            except Exception:
                pass

            rect = _RECT()
            user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
            if not user32.GetWindowRect(ctypes.c_void_p(fg), ctypes.byref(rect)):
                return False
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            hmon = user32.MonitorFromWindow(ctypes.c_void_p(fg), 2)  # NEAREST
            if not hmon:
                return False
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            if not user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
                return False

            # DPI 缩放因子：DPI-aware 进程下 GetWindowRect 是物理像素，rcMonitor 是逻辑像素，
            # 必须换算到同一坐标系才可比（见函数 docstring）。
            scale = 1.0
            if shcore is not None:
                try:
                    shcore.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                        ctypes.POINTER(ctypes.c_uint),
                                                        ctypes.POINTER(ctypes.c_uint)]
                    shcore.GetDpiForMonitor.restype = ctypes.c_int
                    dpiX = ctypes.c_uint(0)
                    dpiY = ctypes.c_uint(0)
                    # 0 = MDT_EFFECTIVE_DPI
                    if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpiX), ctypes.byref(dpiY)) == 0:
                        if dpiX.value > 0:
                            scale = dpiX.value / 96.0
                except Exception:
                    scale = 1.0

            m = mi.rcMonitor
            tol = 4
            # 逻辑坐标比较：窗口物理像素 / scale → 逻辑像素，与 rcMonitor(逻辑) 比
            log_ok = (abs(rect.left / scale - m.left) <= tol
                      and abs(rect.top / scale - m.top) <= tol
                      and abs(rect.right / scale - m.right) <= tol
                      and abs(rect.bottom / scale - m.bottom) <= tol)
            if log_ok:
                return True
            # 物理坐标比较：rcMonitor(逻辑) * scale → 物理像素，与窗口物理像素比
            # 两种坐标系假设都覆盖，确保不同 DPI aware 状态下都能正确判定全屏。
            phys_ok = (abs(rect.left - m.left * scale) <= tol
                       and abs(rect.top - m.top * scale) <= tol
                       and abs(rect.right - m.right * scale) <= tol
                       and abs(rect.bottom - m.bottom * scale) <= tol)
            return phys_ok
        except Exception:
            return False

    def _watch_fullscreen(self):
        """轮询前台全屏状态：进入全屏→隐藏球(+浮窗)消除闪烁；退出全屏→恢复。

        用 _fs_hidden 标记『因全屏而隐藏』，与用户手动收托盘 _ball_hidden 严格区分：
        用户已把球收进托盘时，全屏逻辑不插手；退出全屏也只恢复『因全屏隐藏』的球。"""
        try:
            fs = self._is_fullscreen_foreground()
            if fs and not self._fs_hidden and not self._ball_hidden:
                # 进入全屏：把球和浮窗藏起来（withdraw 不销毁，退出全屏再亮出）
                self._fs_hidden = True
                try:
                    if self.panel is not None and self.panel.root is not None \
                            and self.panel.root.winfo_viewable():
                        self.panel.hide()
                except Exception:
                    pass
                try:
                    if self.ball is not None and self.ball.win is not None:
                        self.ball.win.withdraw()
                except Exception:
                    pass
            elif not fs and self._fs_hidden:
                # 退出全屏：恢复球（仅当用户没在此期间手动收托盘）
                self._fs_hidden = False
                if not self._ball_hidden:
                    try:
                        if self.ball is not None and self.ball.win is not None:
                            self.ball.win.deiconify()
                            self.ball.win.lift()
                            self.ball.win.attributes("-alpha", 0.9)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            try:
                self._root.after(500, self._watch_fullscreen)
            except Exception:
                self._fs_watch_on = False

    def _hide_to_tray(self):
        """收进托盘：隐藏译球与浮窗，但保留根、主循环与托盘图标（仍在后台运行）。

        保险：若托盘图标实际没显示出来（visible=False），则绝不做 withdraw，
        否则球消失后没有任何入口能唤回 —— 表现为「消失不见」。
        """
        if self._tray is None or not getattr(self._tray, "visible", False):
            print("[翻译] 托盘图标未就绪，暂不隐藏（译球保持可见，程序仍在运行）")
            return
        self._ball_hidden = True
        try:
            if self.panel is not None and self.panel.root is not None:
                self.panel.hide()
        except Exception:
            pass
        try:
            if self.ball is not None and self.ball.win is not None:
                self.ball.win.withdraw()   # 子 Toplevel 的 withdraw 安全（只影响球自身）
        except Exception:
            pass

    def _ensure_ball_visible(self):
        """二次保险：withdraw 后的窗口 deiconify 有时 WM 仍保持透明/隐藏，稍后再确认一次亮出。"""
        try:
            if self.ball is not None and self.ball.win is not None:
                self.ball.win.deiconify()
                self.ball.win.lift()
                self.ball.win.attributes("-alpha", 0.9)
        except Exception:
            pass

    def _show_from_tray(self):
        """从托盘唤回译球：显示球，并把浮窗刚性重贴回球旁（若浮窗本就可见则一并恢复）。

        关键修复：若球正处于『收起(吸边)』状态，必须显式 uncollapse 恢复到屏内可见位置
        ——否则只 deiconify 会停留在收起的边缘位置，看起来像『点显示却打不开』。"""
        self._ball_hidden = False
        try:
            if self.ball is not None and self.ball.win is not None:
                self.ball.win.deiconify()
                self.ball.win.lift()
                # 若球收起在边缘：恢复到收起前的最后可见位置（_ball_pos），并清除收起标记
                if getattr(self.ball, "_edge", None) is not None:
                    if self._ball_pos is not None:
                        self.ball.uncollapse(self._ball_pos)
                    else:
                        self.ball.uncollapse()
                else:
                    self.ball.win.attributes("-alpha", 0.9)
                # 二次保险：一点延迟后再次确认亮出，规避 WM 偶发保持透明
                self._root.after(40, self._ensure_ball_visible)
        except Exception:
            pass
        try:
            bx = self.ball.win.winfo_x()
            by = self.ball.win.winfo_y()
            # 保险：若当前位置完全在屏外（极端情况），强制拉回屏内
            xx, yy = self.ball.clamp_to_visible(bx, by)
            if (xx, yy) != (bx, by):
                self.ball.win.geometry(f"+{xx}+{yy}")
                bx, by = xx, yy
            self._ball_pos = (bx, by)
            if (self.panel is not None and self.panel.root is not None
                    and self.panel.root.winfo_viewable()):
                self._place_panel_rigid(bx, by)
        except Exception:
            pass

    def run_sync(self):
        """主线程跑 tkinter mainloop（独立测试用，最稳）。
        热键在 keyboard 后台线程触发，重活在 worker 线程做，刷新通过 panel.after 切回 UI 线程。
        """
        self._hotkey_handle = register_hotkey(self.hotkey, self._on_hotkey)
        self.panel.run_sync()

    def run_with_ball(self):
        """悬浮球常驻模式：唯一 Tk 根下挂『悬浮球 + 翻译浮窗』两个 Toplevel。

        - 悬浮球常驻桌面：点球或按热键触发翻译；不操作时保持可见（不自动吸边隐藏）
        - 翻译浮窗默认隐藏，触发时才显示；点 × 只隐藏浮窗（悬浮球仍在）
        - 右键悬浮球 → 退出整个插件
        """
        import tkinter as tk
        from .ball import TranslatorBall

        root = tk.Tk()
        # 关键：根窗口必须是「正常可见」状态，绝不能用 root.withdraw() 隐藏，也不能用
        # root.attributes("-alpha", 0.0) 设透明。这两种「特殊」根状态在 Windows 上都会让根之下的
        # 子 Toplevel（悬浮球）显示不稳定——点球弹浮窗(deiconify)时球会被连带隐藏/变透明，
        # 表现就是「点一下球就没了」。根窗口透明和 withdraw 是同一个坑的两种写法，都不可取。
        # 正确做法：让根以 overrideredirect 1x1 置于屏幕角落(0,0) 的「正常可见」窗口存在——
        # 关键：必须 on-screen 且非透明（屏外/透明在 Windows 上都会让子窗口状态不稳，
        # 表现为「点球弹浮窗后球被连带隐藏」，多点几次就消失）。1x1 本身几乎不可见，
        # overrideredirect 又避免任务栏按钮；球与浮窗各自独立显隐、互不连坐。
        root.overrideredirect(True)
        root.geometry("1x1+0+0")
        self._root = root

        # 翻译浮窗：依附根，默认隐藏；点×只隐藏（悬浮球常驻）
        self.panel = TranslatorPanel(master=root)
        self.panel.on_close = lambda: self.panel.hide()
        self.panel.on_capture = self._on_capture      # 弹窗里「截取当前页面」
        self.panel.on_translate = self._on_translate  # 弹窗里「翻译当前页面」
        self.panel.on_text_translate = self._on_text_translate  # 弹窗里「文本翻译」
        self.panel.build()
        # 双向联动：拖动弹窗（系统标题栏）时同步移动球（球带着窗走 见 _on_ball_move；
        # 窗带着球走 见 _on_panel_move）。<Configure> 在移动/缩放时触发。
        if self.panel.root is not None:
            # add="+"：叠加绑定，绝不覆盖面板自身在 _build_window 里绑的字体缩放回调 _on_configure
            self.panel.root.bind("<Configure>", self._on_panel_move, add="+")

        # 悬浮球：常驻、点球弹出操作弹窗（不再一点就翻译）、右键退出
        # 读取已保存的球大小（设置里改过则下次启动生效，这里应用）
        _ball_size = 54
        try:
            import database
            _sz = database.get_setting("ball_size")
            if _sz:
                _sz = int(_sz)
                if 36 <= _sz <= 96:
                    _ball_size = _sz
        except Exception:
            pass
        self.ball = TranslatorBall(master=root, on_click=self._open_panel,
                                   on_exit=self._exit_app, on_move=self._on_ball_move,
                                   on_hide=self._hide_to_tray,
                                   on_drop=self._save_ball_pos,
                                   on_settings=self._open_settings,
                                   on_about=self._open_about,
                                   on_text=self._open_text_translate,
                                   size=_ball_size,
                                   edge_suspend=self._overlay_active)
        self.ball.build()
        # 恢复上次记忆的球位置 + 应用已保存设置（吸边开关等）
        self._restore_ball_pos()
        self._apply_saved_settings()

        # 初始化刚体联动基准：以球当前位置为权威，面板尺寸记初始值
        self._ball_pos = (self.ball.win.winfo_x(), self.ball.win.winfo_y())
        self._panel_last = None
        self._panel_last_size = (self.panel.root.winfo_width() or 520,
                                 self.panel.root.winfo_height() or 380)
        self._ball_hidden = False

        # 系统托盘：启动后译球可收进任务栏右下角折叠箭头（左键唤出 / 右键菜单退出）。
        # 托盘在独立线程跑 pystray 自己的消息循环，与 tkinter 主循环互不干扰；
        # 回调里通过 root.after(0, ...) 切回主线程操作 tkinter 控件。
        self._start_tray()

        # 前台全屏检测：全屏应用(游戏/视频/PPT放映)在前时自动把球藏起来，避免置顶球与
        # 全屏窗口争 z-order 导致的闪烁；退出全屏再自动亮出。轮询在主线程 after 里跑。
        if not self._fs_watch_on:
            self._fs_watch_on = True
            self._root.after(800, self._watch_fullscreen)

        self._hotkey_handle = register_hotkey(self.hotkey, self._on_hotkey)
        # 退出热键：Ctrl+Shift+Q（独立于翻译热键）。注意：tkinter 在 Windows 上会吞掉
        # 控制台 Ctrl+C 信号，SIGINT 处理器不可靠，所以退出的「主力」用 keyboard 全局钩子。
        self._quit_handle = keyboard.add_hotkey("ctrl+shift+q", self._request_exit)
        self._install_signal_handlers()     # Ctrl+C（SIGINT）仅作终端焦点下的后备
        print(f"[翻译] 悬浮球已常驻：点球或按 {self.hotkey} 触发翻译；"
              f"右键球 或 Ctrl+Shift+Q 退出（Ctrl+C 在 tkinter 下不可靠）")
        try:
            root.mainloop()
        except KeyboardInterrupt:
            # 兜底：万一 SIGINT 没被 handler 接住，直接走退出流程
            self._exit_app()
        # 主循环退出后，强制兜底（防止残留线程卡住进程）
        self._hard_exit()

    def _exit_app(self):
        """退出整个插件：右键球 / Ctrl+Shift+Q / 托盘「退出」都会走到这里。

        顺序很关键：先停托盘图标（pystray 线程）→ 摘掉全局键盘钩子（否则 keyboard
        监听线程卡住、进程关不掉）→ 销毁球与浮窗、退出 Tcl 主循环。
        """
        # 先停托盘图标（pystray 在自己的线程跑，stop() 可跨线程调用）
        try:
            if self._tray is not None:
                self._tray.stop()
                self._tray = None
        except Exception:
            pass
        if self._hotkey_handle:
            unregister(self._hotkey_handle)
            self._hotkey_handle = None
        # 彻底卸载所有键盘钩子，让库内监听线程退出
        try:
            unhook_all()
        except Exception:
            pass
        # 移除退出热键（Ctrl+Shift+Q）
        if getattr(self, "_quit_handle", None):
            try:
                keyboard.remove_hotkey(self._quit_handle)
            except Exception:
                pass
            self._quit_handle = None
        try:
            if self.ball is not None:
                self.ball.destroy()
        except Exception:
            pass
        try:
            self.panel.hide()
        except Exception:
            pass
        try:
            if self._root is not None:
                self._root.quit()
                self._root.destroy()
        except Exception:
            pass
