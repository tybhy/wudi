"""视觉翻译：把整张截图直接发给 DeepSeek V4 视觉模型（识图 API）。

这是"复刻 DeepSeek App 图转文逻辑"的关键：
不再用 easyocr 把图切成几百块，而是把截图整张发给多模态模型，
让它一次完成「识别 + 翻译 + 自动归组」，返回结构化 JSON。

- 复用无敌 AI 设置里的 DeepSeek API Key（database.get_setting）
- 视觉模型用 deepseek-v4-flash（也可用 translator_vision_model 配置覆盖）
- 接口与文本接口共用 https://api.deepseek.com/v1/chat/completions
- 图片以 base64 (JPEG) 放进请求体，OpenAI 兼容格式

注意：视觉模型返回的 bbox 是"近似"坐标（不如 easyocr 精确），
但已经足够在截图上圈出大致位置、配合右侧精确译文使用。
"""

import base64
import io
import json
import re
from typing import List, Dict, Any, Optional, Tuple

import requests


_SYSTEM = (
    "你是游戏/软件截图翻译引擎。下面是一张游戏或软件界面的截图，"
    "里面可能包含英文或日文等外语文字。请识别所有外语文字并翻译成简体中文，"
    "保留专有名词（人名、地名、技能名、道具名可保留英文或音译）。"
    "把紧密相关、属于同一个 UI 元素的文字合并成一条，不要逐字拆分。"
)

_USER = (
    "请以 JSON 数组返回，每个元素格式如下：\n"
    "{\"bbox\": [x1, y1, x2, y2], \"orig\": \"原文\", \"trans\": \"译文\", \"desc\": \"一句话说明这是什么UI元素，例如:左上角任务提示 / 中央确认按钮 / 右下角血量\"}\n"
    "要求：\n"
    "1. bbox 是该文字块在图片中的像素坐标 [左, 上, 右, 下]（不是归一化比例）。\n"
    "2. 把同一行、同一按钮、同一标签+数值等紧密相关文字合并为一条，显著减少条目数量。\n"
    "3. 只返回 JSON 数组本身，不要任何解释文字，也不要用 ``` 代码块包裹。\n"
    "4. 如果图片里没有可识别的外语文字，返回空数组 []。\n"
)


def _config() -> dict:
    """从数据库读配置（懒加载，避免导入时连库）。

    视觉翻译必须用 DeepSeek V4 的视觉模型（deepseek-v4-flash 或 deepseek-v4-pro），
    旧的 deepseek-chat 是纯文本模型，不支持图片输入 → 发图给它只会返回空数组。

    优先级：
      1. 数据库里的 translator_vision_model（如用户明确指定了专用视觉模型）
      2. deepseek-v4-flash（默认：视觉能力强、最便宜、$0.14/M tokens）

    注意：不复用 ai_client._get_config() 的 model 字段做 fallback——
    那个字段默认是 deepseek-chat（纯文本），拿它当视觉模型会 100% 返回空结果。
    """
    import database
    import ai_client
    base = ai_client._get_config()  # 无敌『模型设置』里的 api_url / api_key / model
    # 译球可单独配置 API；留空则复用无敌的
    api_url = (database.get_setting("translator_api_url") or "").strip() or base["api_url"]
    api_key = (database.get_setting("translator_api_key") or "").strip() or base["api_key"]
    vision_model = (database.get_setting("translator_vision_model") or "").strip()
    m = vision_model or "deepseek-v4-flash"  # deepseek-chat 纯文本不支持图片，不能当视觉模型
    print(f"[翻译·视觉] 模型={m}  API={api_url}")
    return {
        "api_url": api_url,
        "api_key": api_key,
        "model": m,
    }


def _encode_image(image) -> str:
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode("utf-8")


def _extract_json_array(text: str) -> list:
    """从模型回复里尽量稳健地抠出 JSON 数组。"""
    text = (text or "").strip()
    # 去掉可能的代码块包裹
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    # 找第一个 [ 到最后一个 ]
    s, e = text.find("["), text.rfind("]")
    if s != -1 and e != -1 and e > s:
        text = text[s:e + 1]
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def _to_quad_bbox(bbox, iw, ih):
    """把 [x1,y1,x2,y2] 转成 4 点格式；支持归一化(0~1)坐标。"""
    if not bbox or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox)
    except Exception:
        return None
    # 归一化判定：所有值都 <= 1.2 视为 0~1 比例
    if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.2:
        x1, y1, x2, y2 = x1 * iw, y1 * ih, x2 * iw, y2 * ih
    x1, y1, x2, y2 = max(0, x1), max(0, y1), max(0, x2), max(0, y2)
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


def vision_translate(image, langs=None, mock: bool = False, model: str = None) -> Tuple[List[dict], List[dict]]:
    """把截图发给 DeepSeek 视觉模型，返回 (blocks, items)。

    blocks: [{index, bbox(4点), text}] 用于面板画红框
    items:  [{orig, trans, desc}] 用于右侧译文栏
    """
    if mock:
        return _mock_vision()
    if image is None:
        return [], []

    cfg = _config()
    if not cfg["api_key"]:
        raise RuntimeError("请先在无敌 AI 设置里配置 DeepSeek API Key")
    m = model or cfg["model"]

    url = cfg["api_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    b64 = _encode_image(image)
    content = [
        {"type": "text", "text": _USER},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ]
    body = {
        "model": m,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": content},
        ],
        "temperature": 0.3,
        "stream": False,
        "max_tokens": 4000,
    }

    try:
        resp = requests.post(url, headers=headers, json=body, timeout=90)
    except requests.exceptions.Timeout:
        raise RuntimeError("DeepSeek 视觉接口响应超时（请重试，或换用 ocr 模式）")
    except requests.exceptions.ConnectionError:
        raise RuntimeError("网络连接失败，无法调用视觉接口")

    if resp.status_code != 200:
        raise RuntimeError(f"视觉接口错误 [{resp.status_code}]: {resp.text[:120]}")

    data = resp.json()
    text = data["choices"][0]["message"]["content"]
    print(f"[翻译·视觉] 模型回复（前200字）: {(text or '')[:200]}")
    return _parse_vision(text, image)


def _parse_vision(text: str, image) -> Tuple[List[dict], List[dict]]:
    arr = _extract_json_array(text)
    iw, ih = (image.size if image else (1920, 1080))
    blocks, items = [], []
    for i, el in enumerate(arr, 1):
        if not isinstance(el, dict):
            continue
        orig = str(el.get("orig", "")).strip()
        if not orig:
            continue
        bbox = _to_quad_bbox(el.get("bbox"), iw, ih)
        blocks.append({"index": i, "bbox": bbox, "text": orig})
        items.append({
            "orig": orig,
            "trans": str(el.get("trans", "")).strip(),
            "desc": str(el.get("desc", "")).strip(),
        })
    return blocks, items


def _mock_vision() -> Tuple[List[dict], List[dict]]:
    """假数据：模拟视觉模型一次归组后的结果（无需 API）。"""
    blocks = [
        {"index": 1, "bbox": [[100, 100], [520, 100], [520, 160], [100, 160]],
         "text": "Quest Accepted"},
        {"index": 2, "bbox": [[760, 520], [1280, 520], [1280, 580], [760, 580]],
         "text": "Press SPACE to continue"},
        {"index": 3, "bbox": [[1500, 950], [1780, 950], [1780, 1000], [1500, 1000]],
         "text": "HP 85 / 100"},
        {"index": 4, "bbox": [[1700, 80], [1880, 80], [1880, 140], [1700, 140]],
         "text": "Settings"},
    ]
    items = [
        {"orig": "Quest Accepted", "trans": "任务已接受", "desc": "左上角的任务提示"},
        {"orig": "Press SPACE to continue", "trans": "按空格继续", "desc": "中央的继续按钮"},
        {"orig": "HP 85 / 100", "trans": "生命值 85 / 100", "desc": "右下角的血量条"},
        {"orig": "Settings", "trans": "设置", "desc": "右上角的设置入口"},
    ]
    return blocks, items
