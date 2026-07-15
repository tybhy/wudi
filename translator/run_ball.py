"""悬浮球常驻模式入口。

用法：
    python translator/run_ball.py                  # 真实模式：悬浮球常驻，点球/按热键翻译
    python translator/run_ball.py --mock           # mock：点球显示假翻译结果（验证外观）

说明：
    悬浮球常驻桌面；点球或按热键(Ctrl+Shift+T)触发翻译，弹出翻译浮窗；
    浮窗点×只隐藏（球仍在）。
    系统托盘：启动后任务栏右下角折叠箭头里会出现译球图标——
        左键图标 = 显示译球；右键图标 = 菜单（显示译球 / 退出）；
        右键译球本身 = 菜单（隐藏到托盘 / 退出翻译插件）。
    收进托盘后程序仍在后台运行，随时从托盘唤回；只有「退出」才会真正关闭。
"""

import argparse
import atexit
import os
import subprocess
import sys
import tempfile

# 单实例锁文件：翻译插件常驻后台，禁止重复启动（两个球 + 两份热键会互相打架）
LOCK_PATH = os.path.join(tempfile.gettempdir(), "wudi_translator.lock")

# 把项目根目录加进 sys.path，保证能 import ai_client / database
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ensure_deps(mode: str, mock: bool = False):
    """依赖自检：检测缺失的第三方库，提示用户手动安装（不自动联网安装，
    避免卡住界面 / 依赖网络）。

    必须在 import 任何可能缺失的第三方库之前调用。已装的跳过，只有缺失的才提示。
    """
    # 核心依赖（托盘 + 截图 + 热键 + API 调用，任何模式都需要）
    core = [("pystray", "pystray"), ("PIL", "Pillow"),
            ("mss", "mss"), ("requests", "requests"), ("keyboard", "keyboard")]
    # ocr 模式额外需要本地识别库（easyocr 会拉 torch，体积/首次加载都很重）；
    # mock 模式只验证外观、不真做 OCR，故跳过这些重量级依赖，启动明显更快。
    extra = [("easyocr", "easyocr"), ("numpy", "numpy")] if (mode == "ocr" and not mock) else []
    missing = []
    for mod, pkg in core + extra:
        try:
            __import__(mod)
        except Exception:
            missing.append(pkg)
    if not missing:
        return
    print(f"[翻译] 缺少依赖：{', '.join(missing)}")
    print(f"[翻译] 请先手动安装：pip install {' '.join(missing)}")
    print(f"[翻译] （已改为不再自动安装，以免在无网络环境下卡住或静默失败）")
    raise SystemExit(1)


def _another_instance_running():
    """单实例防护（PID 锁文件）：锁文件存在且其记录的进程仍存活 ⇒ 已有实例在跑。

    用 PID 存活探测（而非单纯文件存在）判断，避免上次异常退出留下的残锁把正常启动挡在门外。
    Windows 下用 kernel32.OpenProcess+WaitForSingleObject 探测——比 os.kill(pid,0) 可靠：
    后者在 Windows 的 sig=0 实际是 GenerateConsoleCtrlEvent（发 Ctrl+C），语义不同且可能误触发。"""
    if not os.path.exists(LOCK_PATH):
        return False
    try:
        with open(LOCK_PATH, "r") as f:
            pid = int(f.read().strip())
    except Exception:
        return False  # 文件损坏：视为无实例，后续会覆盖重建
    return _pid_alive(pid)


def _pid_alive(pid):
    """跨平台进程存活探测。Windows 用 OpenProcess+WaitForSingleObject（毫秒级、不发送任何信号）；
    其余平台用 os.kill(pid,0)。"""
    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
            kernel32.WaitForSingleObject.restype = ctypes.c_uint
            kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            PROCESS_QUERY_INFORMATION = 0x0400
            SYNCHRONIZE = 0x00100000
            handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | SYNCHRONIZE, False, pid)
            if not handle:
                return False  # 进程不存在
            try:
                # WAIT_TIMEOUT(0x102)=进程仍在运行；WAIT_OBJECT_0(0)=已退出（信号态）
                return kernel32.WaitForSingleObject(handle, 0) == 0x00000102
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _write_lock():
    try:
        with open(LOCK_PATH, "w") as f:
            f.write(str(os.getpid()))
        atexit.register(_remove_lock)
    except Exception:
        pass


def _remove_lock():
    try:
        os.remove(LOCK_PATH)
    except Exception:
        pass


def main():
    # DPI 感知（Windows）：必须在创建任何窗口前设置，否则高缩放屏(125%/150%)上
    # tkinter 窗口发虚、透明圆边错位。PROCESS_PER_MONITOR_DPI_AWARE=2。
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    # 单实例防护：重复启动时，后者直接退出，避免两个球/两份热键互相打架
    if _another_instance_running():
        print("[翻译] 翻译插件已在运行，本实例将退出（请勿重复启动）。")
        raise SystemExit(0)
    _write_lock()
    parser = argparse.ArgumentParser(description="翻译插件 悬浮球常驻模式")
    parser.add_argument("--mock", action="store_true", help="使用假数据，不调用 OCR / DeepSeek")
    parser.add_argument("--langs", default="en,ja", help="OCR 识别语言（逗号分隔），默认 en,ja")
    parser.add_argument("--hotkey", default="ctrl+shift+t", help="全局热键组合")
    parser.add_argument("--mode", default="ocr", choices=["ocr", "vision"],
                        help="ocr=本地easyocr识别+DeepSeek翻译(默认,立刻可用)；vision=硅基流动视觉模型(需配API Key)")
    args = parser.parse_args()

    # 依赖自检（在任何第三方 import 之前；缺包自动装，用户无需手动 pip install）
    _ensure_deps(args.mode, mock=args.mock)

    # 确保数据库就绪（vision.py / translate.py 依赖 database.get_setting 读 API Key）
    import database
    database.init_db()

    from translator.controller import TranslatorController

    langs = [x.strip() for x in args.langs.split(",") if x.strip()]
    ctrl = TranslatorController(hotkey=args.hotkey, langs=langs,
                                mode=args.mode, mock=args.mock)
    try:
        ctrl.run_with_ball()
    except KeyboardInterrupt:
        pass
    finally:
        ctrl.stop()
        print("\n[翻译] 已退出")


if __name__ == "__main__":
    main()
