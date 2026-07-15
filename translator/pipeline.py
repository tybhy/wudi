"""翻译管线编排：截图 → OCR/视觉 → DeepSeek 翻译。

两种模式：
  - mode="ocr"   ：easyocr 识别（接 cluster 合并碎片）→ 文本模型逐条翻译。
                  红框坐标精确，适合要"指哪翻哪"的场景。
  - mode="vision"：截图整张发给 DeepSeek V4 视觉模型，一次完成识别+翻译+归组。
                  最像 DeepSeek App，最不"散"，但框坐标为模型近似。

对外暴露分阶段函数（供 controller 做"先出截图→加载中→出译文"的体验），
也保留 run_translate() 一次性出结果（供控制台验证）。

mock 模式用于没有装 OCR / 没配 API 时验证整体流程。
"""

from typing import List, Dict, Any, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from .ocr import ocr_image
from .capture import capture_full_screen, capture_monitor_at
from .translate import translate_blocks
from . import cluster
from . import vision


# ---------------------------------------------------------------------------
# 分阶段函数（controller 用）
# ---------------------------------------------------------------------------

def capture_screen(mock: bool = False, ball_pos=None) -> Optional[Image.Image]:
    """截图。mock 时返回一张模拟游戏界面图（用于看浮窗外观）。
    ball_pos: 球的屏幕坐标 (x, y)，非 mock 时截取球所在的那块显示器（双屏支持）。
    ball_pos=None 时退回截取主屏（单屏/独立测试安全）。"""
    if mock:
        img, _ = _mock_data()
        return img
    if ball_pos is not None:
        return capture_monitor_at(ball_pos[0], ball_pos[1])
    return capture_full_screen()


def ocr_screen(image, langs: List[str] = None, mock: bool = False) -> List[Dict[str, Any]]:
    """OCR 识别 + 合并碎片。返回 [{text, bbox(4点)}]。"""
    if langs is None:
        langs = ["en", "ja"]
    if mock:
        _, blocks = _mock_data()
        return blocks
    raw = ocr_image(image, langs=langs)
    blocks = [b for b in raw if b.get("text", "").strip()]
    blocks = cluster.cluster_blocks(blocks)   # 关键：合并相近碎片，减少条目数
    return blocks


def vision_stage(image, langs: List[str] = None, mock: bool = False) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """视觉模式：整图发给 DeepSeek V4，返回 (blocks, items)。"""
    return vision.vision_translate(image, langs=langs, mock=mock)


def mock_items() -> List[Dict[str, Any]]:
    """mock 模式的假译文（ocr 模式用）。"""
    return _mock_items()


def run_translate(langs: List[str] = None, mock: bool = False, mode: str = "vision") -> Dict[str, Any]:
    """跑完整管线，返回结构化结果字典：
        {"image", "blocks":[{index,bbox,text}], "items":[{orig,trans,desc}]}
    """
    if langs is None:
        langs = ["en", "ja"]

    image = capture_screen(mock)

    if mode == "vision":
        blocks, items = vision_stage(image, langs, mock)
    else:
        blocks = ocr_screen(image, langs, mock)
        if mock:
            items = _mock_items()
        else:
            items = translate_blocks(blocks, stream=False)

    # 编号（面板红框序号）
    for i, b in enumerate(blocks, 1):
        b["index"] = i

    # 兜底对齐：items 少于 blocks 时补空
    while len(items) < len(blocks):
        items.append({"orig": blocks[len(items)].get("text", ""), "trans": "", "desc": ""})

    return {"image": image, "blocks": blocks, "items": items}


# ---------------------------------------------------------------------------
# 控制台打印
# ---------------------------------------------------------------------------

def format_result(result: Dict[str, Any]) -> str:
    lines = []
    for i, item in enumerate(result.get("items", []), 1):
        orig = item.get("orig", "")
        trans = item.get("trans", "") or "（翻译失败）"
        desc = item.get("desc", "")
        line = f"{i}. {orig} → {trans}"
        if desc:
            line += f"  （{desc}）"
        lines.append(line)
    return "\n".join(lines) if lines else "（没有识别到任何文字）"


# ---------------------------------------------------------------------------
# 假数据
# ---------------------------------------------------------------------------

def _mock_data():
    """假数据：生成一张模拟游戏界面的背景图 + 4 个文字块。
    注意：这里故意让 4 个块彼此分开，模拟"已被合并/已是独立 UI 元素"的状态。
    """
    W, H = 1920, 1080
    img = Image.new("RGB", (W, H), (28, 32, 46))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("msyh.ttc", 30)
    except Exception:
        font = ImageFont.load_default()

    blocks = [
        {"text": "Quest Accepted", "bbox": [[100, 100], [520, 100], [520, 160], [100, 160]]},
        {"text": "Press SPACE to continue", "bbox": [[760, 520], [1280, 520], [1280, 580], [760, 580]]},
        {"text": "HP 85 / 100", "bbox": [[1500, 950], [1780, 950], [1780, 1000], [1500, 1000]]},
        {"text": "Settings", "bbox": [[1700, 80], [1880, 80], [1880, 140], [1700, 140]]},
    ]
    for b in blocks:
        xs = [p[0] for p in b["bbox"]]
        ys = [p[1] for p in b["bbox"]]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        draw.rectangle([x1, y1, x2, y2], fill=(60, 66, 86))
        draw.text((x1 + 8, y1 + 8), b["text"], fill=(235, 238, 245), font=font)
    draw.rectangle([0, 0, W, 40], fill=(18, 22, 34))
    return img, blocks


def _mock_items():
    return [
        {"orig": "Quest Accepted", "trans": "任务已接受", "desc": "左上角的任务提示"},
        {"orig": "Press SPACE to continue", "trans": "按空格继续", "desc": "中央的继续按钮"},
        {"orig": "HP 85 / 100", "trans": "生命值 85 / 100", "desc": "右下角的血量条"},
        {"orig": "Settings", "trans": "设置", "desc": "右上角的设置入口"},
    ]
