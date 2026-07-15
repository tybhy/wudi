"""无敌 AI — 共用的 Windows 原生文件对话框（基于 tkinter）

把 chat / settings / history 三处各自写的「选择文件 / 保存文件」对话框合并成一份，
消除重复代码。

重要：tkinter（Python 内置窗口库）的 import 必须放在函数内部、按需导入，
因为它的主窗口事件循环会和 Flet 的 Flutter 事件循环冲突，导致 Flet 窗口闪退。
只有用户真正点击按钮需要弹窗时，才临时导入并创建 Tk 根。
"""

from __future__ import annotations


def tk_select_file(file_types=None, title: str = "选择文件", multiple: bool = False, **kwargs):
    """弹出 Windows 原生「打开文件」对话框。

    multiple=True 时允许多选，返回路径【列表】（未选 / 取消返回 None）；
    否则返回单个路径或 None。

    注意：兼容旧调用代码误用 filetypes= 关键字传类型（本函数参数名是
    file_types），这里一并接纳，避免 KeyError。
    """
    import tkinter as tk
    from tkinter import filedialog

    # 兼容 filetypes= 旧写法
    ftypes = file_types if file_types is not None else kwargs.get("filetypes")
    ftypes = ftypes or []

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    if multiple:
        paths = filedialog.askopenfilenames(title=title, filetypes=ftypes)
        root.destroy()
        # 返回值为 tuple；未选时为空 tuple
        return list(paths) if paths else None
    path = filedialog.askopenfilename(title=title, filetypes=ftypes)
    root.destroy()
    return path if path else None


def tk_save_file(file_types, title: str = "保存文件", default_name: str = "",
                 defaultextension: str = ""):
    """弹出 Windows 原生「保存文件」对话框，返回保存路径或 None（取消）。

    defaultextension: 用户没手填扩展名时自动补上的扩展名，例如 ".zip" / ".md"。
    """
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.asksaveasfilename(
        title=title, filetypes=file_types,
        initialfile=default_name, defaultextension=defaultextension,
    )
    root.destroy()
    return path if path else None


def tk_select_folder(title: str = "选择文件夹"):
    """弹出 Windows 原生「选择文件夹」对话框，返回所选目录路径或 None（取消）。"""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askdirectory(title=title)
    root.destroy()
    return path if path else None
