"""小应用启动器（从无敌 AI 内部拉起独立子进程的小工具）。

译球（悬浮翻译）是 tkinter 程序，与无敌 AI 的 Flet 主循环不能跑在同一个进程里，
因此这里用「独立子进程」的方式启动：
  - 开发模式：用当前 Python 解释器跑 translator/run_ball.py
  - 打包后：优先用 translator/run_ball.exe，否则用系统 .py 文件关联打开
  - 子进程日志重定向到 data/logs/translator.log，Windows 下脱离父控制台，避免弹黑框
  - 不阻塞无敌 AI 主界面

所有配置（翻译模式 / 视觉模型 / 演示模式）都从共享的 wudi.db 读取，
与无敌 AI 设置页完全打通。
"""

import os
import sys
import tempfile
import subprocess

import database


# 与 translator/run_ball.py 里的单实例锁路径保持一致
LOCK_PATH = os.path.join(tempfile.gettempdir(), "wudi_translator.lock")


def is_translator_running():
    """译球是否已经在运行（按单实例锁文件的 PID 存活探测判断）。"""
    if not os.path.exists(LOCK_PATH):
        return False
    try:
        with open(LOCK_PATH, "r") as f:
            pid = int(f.read().strip())
    except Exception:
        return False
    return _pid_alive(pid)


def _pid_alive(pid):
    """跨平台进程存活探测（与 run_ball.py 同一套逻辑）。"""
    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
            kernel32.WaitForSingleObject.restype = ctypes.c_uint
            kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(0x0400 | 0x00100000, False, pid)  # QUERY_INFORMATION | SYNCHRONIZE
            if not handle:
                return False
            try:
                # WAIT_TIMEOUT(0x102)=仍在运行；WAIT_OBJECT_0(0)=已退出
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


def launch_translator_ball(page=None, snack_fn=None):
    """从无敌 AI 工作区启动译球悬浮球。

    返回 True 表示已发起启动（不代表进程一定成功）；失败会经 snack_fn 提示。
    snack_fn 签名：snack_fn(消息文本, [颜色])，单参数调用即可。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # wudi/
    script = os.path.join(base, "translator", "run_ball.py")
    if not os.path.exists(script):
        if snack_fn:
            snack_fn("未找到译球程序（translator/run_ball.py）")
        return False

    mode = (database.get_setting("translator_mode", "ocr") or "ocr").strip() or "ocr"
    mock = (database.get_setting("translator_mock", "true") or "true") == "true"

    # 组装命令行
    if getattr(sys, "frozen", False):
        # 打包后：优先独立 exe，否则用 .py 文件关联打开（需系统已把 .py 关联 python）
        exe = os.path.join(base, "translator", "run_ball.exe")
        if os.path.exists(exe):
            cmd = [exe]
        else:
            try:
                os.startfile(script)
                return True
            except Exception as e:
                if snack_fn:
                    snack_fn(f"无法启动译球：{e}")
                return False
    else:
        cmd = [sys.executable, script]

    args = ["--mode", mode]
    if mock:
        args.append("--mock")
    full = cmd + args

    # 日志落盘：避免弹黑框，也保留排错信息
    log_dir = os.path.join(base, "data", "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "translator.log")
    try:
        logf = open(log_path, "a", encoding="utf-8")
    except Exception:
        logf = None

    si = None
    flags = 0
    if sys.platform == "win32":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        flags = 0x00000008  # DETACHED_PROCESS：不分配控制台，避免黑框

    try:
        subprocess.Popen(full, cwd=base, stdout=logf, stderr=logf,
                         startupinfo=si, creationflags=flags)
    except Exception as e:
        if snack_fn:
            snack_fn(f"启动译球失败：{e}")
        return False
    return True


def stop_translator_ball(snack_fn=None):
    """关闭正在运行的译球：按锁文件里的 PID 结束进程并清理锁文件。

    返回 True 表示已尝试关闭（无论进程是否真的被杀，锁都会被清理）。
    """
    if not os.path.exists(LOCK_PATH):
        if snack_fn:
            snack_fn("译球未在运行")
        return False

    pid = None
    try:
        with open(LOCK_PATH, "r") as f:
            pid = int(f.read().strip())
    except Exception:
        pid = None

    killed = False
    if pid:
        if sys.platform == "win32":
            try:
                # /T 结束整个进程树，/F 强制；避免 tkinter 主线程残留
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, timeout=10)
                killed = True
            except Exception:
                killed = False
        else:
            try:
                os.kill(pid, 9)
                killed = True
            except Exception:
                killed = False

    # 进程退出时 atexit 也会删锁；这里兜底清理，确保状态立即刷新
    try:
        os.remove(LOCK_PATH)
    except Exception:
        pass

    if snack_fn:
        snack_fn("译球已关闭" if killed else "已清理译球锁文件")
    return True
