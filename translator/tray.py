"""系统托盘（通知区域）图标：让译球能收进任务栏右下角的折叠箭头里。

用 pystray 实现（跨平台、与 tkinter 互不干扰：pystray 跑在独立线程，
有自己的消息循环；tkinter 主循环在主线程）。

- 左键托盘图标 → 显示译球
- 右键托盘图标 → 菜单：显示译球 / 退出
- 译球收进托盘后程序仍在后台运行，随时可从托盘唤回
"""

import os

from PIL import Image, ImageDraw, ImageFont


def _make_icon_image(size: int = 64) -> Image.Image:
    """画一个青绿色圆角方块 + 白色「译」字的托盘图标（无文字则用纯色方块兜底）。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 青绿色圆角方块背景（与译球主色 #00BFA5 一致）
    draw.rounded_rectangle([4, 4, size - 4, size - 4], radius=14,
                           fill=(0, 191, 165, 255))
    text = "译"
    font = None
    # 优先用系统中文字体，保证「译」能渲染；找不到就退回默认字体(可能不显示中文)
    for cand in ("C:/Windows/Fonts/msyh.ttc",
                 "C:/Windows/Fonts/msyh.ttf",
                 "C:/Windows/Fonts/simhei.ttf"):
        if os.path.exists(cand):
            try:
                font = ImageFont.truetype(cand, int(size * 0.62))
                break
            except Exception:
                font = None
    if font is None:
        try:
            font = ImageFont.load_default()
        except Exception:
            font = None
    if font is not None:
        try:
            bbox = draw.textbbox((0, 0), text, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.text(((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
                      text, fill=(255, 255, 255, 255), font=font)
        except Exception:
            pass
    return img


def create_tray_icon(on_show, on_exit, tooltip: str = "无敌AI·翻译悬浮球",
                     on_settings=None, on_about=None, on_text=None) -> "object":
    """创建并返回一个 pystray.Icon（尚未运行）。

    on_show / on_exit / on_settings / on_about / on_text 会在 pystray 自己的线程里被回调，
    调用方需自行切回 tkinter 主线程（例如 controller 里用 self._root.after(0, ...) 包裹）。

    调用方拿到 icon 后，应放到独立 daemon 线程里 `icon.run()`。
    """
    import pystray
    from pystray import Menu, MenuItem

    image = _make_icon_image()
    items = [MenuItem("显示译球", on_show)]
    if callable(on_text):
        items.append(MenuItem("文本翻译", on_text))
    if callable(on_settings):
        items.append(MenuItem("设置", on_settings))
    if callable(on_about):
        items.append(MenuItem("关于", on_about))
    items.append(MenuItem("退出", on_exit))
    menu = Menu(*items)
    icon = pystray.Icon("wudi_translator", image, tooltip, menu=menu)
    # 左键单击托盘图标 = 显示译球
    icon.on_click = lambda icon_obj, event: on_show()
    return icon
