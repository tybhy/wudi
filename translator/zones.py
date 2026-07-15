"""九宫格分区：把 OCR 文本块按坐标归到 9 个方位区域。

只依赖图像宽高，不依赖任何第三方库，方便单独测试和复用。
"""

# 9 个区域的标签，按 [行][列] 排列：行 0=上 1=中 2=下；列 0=左 1=中 2=右
ZONE_LABELS = [
    ["左上", "中上", "右上"],
    ["左中", "中央", "右中"],
    ["左下", "中下", "右下"],
]


def _clamp_third(v):
    """把 0~1 的比例值映射到 0/1/2 三档（每档占 1/3）。"""
    if v < 1 / 3:
        return 0
    if v < 2 / 3:
        return 1
    return 2


def zone_of_box(bbox, img_width, img_height):
    """根据文本块的四个角点，算出它落在哪个区域。

    bbox: PaddleOCR 返回格式 [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]
    返回: 如 '左上' '中央' 这样的中文方位标签
    """
    xs = [p[0] for p in bbox]
    ys = [p[1] for p in bbox]
    cx = (min(xs) + max(xs)) / 2
    cy = (min(ys) + max(ys)) / 2

    col = _clamp_third(cx / img_width)
    row = _clamp_third(cy / img_height)
    return ZONE_LABELS[row][col]


def zone_of_rect(x1, y1, x2, y2, img_width, img_height):
    """用左上 + 右下两个角点直接算区域（更直观的接口）。"""
    cx = (x1 + x2) / 2
    cy = (y1 + y2) / 2
    col = _clamp_third(cx / img_width)
    row = _clamp_third(cy / img_height)
    return ZONE_LABELS[row][col]
