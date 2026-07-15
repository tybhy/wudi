"""全屏截图（基于 mss，多屏/高 DPI 比 PIL.ImageGrab 更稳）。

capture_full_screen() 返回 PIL.Image（主屏）。
capture_monitor_at(x, y) 返回 PIL.Image（包含该坐标的显示器）——双屏下球在副屏也能正确截取。

懒加载 mss，没装依赖时导入本模块也不会直接报错。
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image


def capture_full_screen() -> "Image":
    """抓取主显示器全屏，返回 PIL.Image。

    高 DPI 缩放的 Windows 上，mss 抓到的是物理像素。
    若发现文字偏小/偏大，后续可改用逻辑分辨率（见 capture_logical_screen）。
    """
    import mss
    from PIL import Image

    with mss.mss() as sct:
        # monitors[0] 是所有显示器的合并大图；monitors[1] 是主显示器
        monitor = sct.monitors[1]
        shot = sct.grab(monitor)
        # mss 返回的是裸像素，转成 PIL.Image 方便后续处理
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    return img


def capture_monitor_at(x: int, y: int) -> "Image":
    """抓取包含坐标 (x, y) 的那块显示器全屏，返回 PIL.Image。

    双屏/多屏下，球可能不在主屏——用球的坐标判断它在哪块屏，只截那块，
    避免截到主屏（看不到用户真正要看的内容）。
    单屏下球坐标一定落在主屏，结果与 capture_full_screen() 一致。
    如果坐标不在任何显示器范围内（极端情况），退回截取主屏。
    """
    import mss
    from PIL import Image

    with mss.mss() as sct:
        # monitors[0] = 所有屏合并边界（不用于截图），monitors[1..N] = 各个显示器
        monitors = sct.monitors
        target = None
        for mon in monitors[1:]:   # 跳过 [0]（合并边界）
            if mon["left"] <= x < mon["left"] + mon["width"] and \
               mon["top"] <= y < mon["top"] + mon["height"]:
                target = mon
                break
        if target is None:
            # 坐标不在任何屏范围内（可能球刚被移到屏外），退回主屏
            target = monitors[1]
        shot = sct.grab(target)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    return img


def capture_logical_screen() -> "Image":
    """抓取主显示器的「逻辑分辨率」全屏（考虑系统缩放，文字大小更接近肉眼所见）。

    适合高 DPI 屏：用 Windows 缩放后的宽高重新 grab，避免 OCR 拿到过大图像。
    """
    import mss
    from PIL import Image
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    # 逻辑宽高（已乘缩放比）
    logical_w = root.winfo_screenwidth()
    logical_h = root.winfo_screenheight()
    root.destroy()

    with mss.mss() as sct:
        monitor = sct.monitors[1]
        shot = sct.grab(monitor)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        # 把物理像素缩到逻辑分辨率
        img = img.resize((logical_w, logical_h))
    return img
