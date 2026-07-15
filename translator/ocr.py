"""OCR 文字识别（easyocr，原生支持英日混合）。

返回统一的文本块列表：
    [{"text": "...", "bbox": [[x1,y1],[x2,y2],[x3,y3],[x4,y4]], "score": 0.9}, ...]

懒加载 Reader，首次调用时才初始化（模型较大，初始化慢，做成单例复用）。
首次初始化会联网下载模型文件，之后离线可用。
"""

from typing import List, Dict, Any

_ocr_reader = None


def _get_reader(langs: List[str] = None):
    global _ocr_reader
    if _ocr_reader is None:
        from easyocr import Reader

        if langs is None:
            langs = ["en", "ja"]  # 默认英语 + 日语混合识别

        # gpu=False 用 CPU 跑；模型首次会联网下载，之后缓存离线可用
        _ocr_reader = Reader(langs, gpu=False)
    return _ocr_reader


def ocr_image(image, langs: List[str] = None) -> List[Dict[str, Any]]:
    """对 PIL.Image 做 OCR，返回文本块列表。"""
    import numpy as np

    if langs is None:
        langs = ["en", "ja"]

    reader = _get_reader(langs)
    arr = np.array(image.convert("RGB"))

    # easyocr 返回：[(bbox, 文本, 置信度), ...]
    # bbox = [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]（左上→右上→右下→左下）
    raw = reader.readtext(arr)

    blocks = []
    for bbox, text, score in raw:
        blocks.append({
            "text": text,
            "bbox": bbox,
            "score": float(score),
        })
    return blocks
