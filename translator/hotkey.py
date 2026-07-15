"""全局热键（keyboard 库）。

在后台线程注册；回调里不要做耗时操作，交给 controller 起工作线程处理。
Windows 上个别组合键可能需要以管理员身份运行才能全局生效。
"""

import keyboard


def register_hotkey(combination: str, callback):
    """注册全局热键，返回注册句柄（用于注销）。"""
    return keyboard.add_hotkey(combination, callback)


def unregister(handle):
    try:
        keyboard.remove_hotkey(handle)
    except Exception:
        pass


def unhook_all():
    """卸载所有全局键盘钩子（退出时调用）。

    关键：keyboard 库内部有一个常驻的监听线程，只要还有钩子就没法退出。
    之前 Ctrl+C 关不掉，就是因为只 remove_hotkey 单个热键、监听线程仍在，
    进程卡住不结束。unhook_all 把所有钩子摘掉，监听线程才会退出、进程才能结束。
    """
    try:
        keyboard.unhook_all()
    except Exception:
        pass
