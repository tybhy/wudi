"""调用 DeepSeek 翻译（复用无敌AI 现有的 ai_client，无需重新接 API）。

输入：OCR 文本块列表（已按 1,2,3... 编号）
输出：结构化列表 [{"orig":..., "trans":..., "desc":...}, ...]
  - orig：原文
  - trans：简体中文译文
  - desc：一句简短中文，说明该文本大概是什么 UI 元素（如「左上角的任务提示」）
"""

import json
import re
from typing import List, Dict, Any


SYSTEM_PROMPT = (
    "你是一个游戏/软件界面翻译引擎。下面会给你若干条界面上的外语文本，已按 1,2,3... 编号。\n"
    "请逐条翻译成简体中文，并额外用一句简短中文说明该文本大概是什么 UI 元素"
    "（例如『左上角的任务提示』『中央的继续按钮』『右下角的血量条』）。\n"
    "规则：\n"
    "1. 专有名词（角色名、技能名、物品名、地名）尽量保留或音译，不要硬翻。\n"
    "2. 严格只输出一个 JSON 数组，不要任何解释、不要 markdown 代码块。\n"
    "3. 数组每个元素格式：{\"orig\": \"原文\", \"trans\": \"译文\", \"desc\": \"简短中文描述\"}。\n"
    "4. 保持编号顺序与输入一致。"
)


def _build_user_message(blocks: List[Dict[str, Any]]) -> str:
    lines = []
    for i, b in enumerate(blocks, 1):
        text = b.get("text", "").strip()
        if text:
            lines.append(f"{i}. {text}")
    return "请翻译以下界面文本，并说明每条大概是什么 UI 元素：\n" + "\n".join(lines)


def _parse_json(text: str):
    """从模型返回中解析 JSON 数组，兼容 ```json 代码块包裹。失败返回 None。"""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
        text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\[.*\]", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


TEXT_SYSTEM_PROMPT = (
    "你是一个专业翻译引擎。用户会给你一段文本，请把它准确、通顺地翻译成简体中文。\n"
    "规则：\n"
    "1. 只输出译文本身，不要任何解释、不要标注、不要 markdown 代码块、不要重复原文。\n"
    "2. 若原文本就是中文，则原样返回（或做必要的润色）。\n"
    "3. 尽量保留原文的分段与换行结构。\n"
    "4. 专有名词（人名、地名、品牌、术语）可保留原文或采用通用译名。"
)


def _translator_config():
    """读取译球独立的 API 配置；任意一项留空则回退到无敌『模型设置』。"""
    import database
    import ai_client
    base = ai_client._get_config()
    api_url = (database.get_setting("translator_api_url") or "").strip() or base["api_url"]
    api_key = (database.get_setting("translator_api_key") or "").strip() or base["api_key"]
    model = (database.get_setting("translator_model") or "").strip() or base["model"]
    return api_url, api_key, model


def translate_text(text: str) -> str:
    """把任意一段文本翻译成简体中文，返回纯译文字符串。

    供『手动粘贴文本翻译』使用，复用无敌AI 的 ai_client.call_ai（从数据库读 api 配置）。
    与 translate_blocks 不同：这里不做 UI 元素编号/描述，只做整段翻译。
    """
    text = (text or "").strip()
    if not text:
        return ""
    from ai_client import call_ai

    au, ak, m = _translator_config()
    messages = [
        {"role": "system", "content": TEXT_SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]
    raw = call_ai(messages, stream=False, api_url=au, api_key=ak, model=m)
    raw = raw if isinstance(raw, str) else str(raw)
    raw = raw.strip()
    # 兼容模型偶尔用代码块包裹
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()
    return raw


def translate_blocks(blocks: List[Dict[str, Any]], stream: bool = False) -> List[Dict[str, Any]]:
    """把 OCR 文本块发给 DeepSeek，返回 [{"orig","trans","desc"}]。

    复用无敌AI 的 ai_client.call_ai（从数据库读 api_url / api_key / model）。
    """
    from ai_client import call_ai

    au, ak, m = _translator_config()
    user_msg = _build_user_message(blocks)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]
    raw = call_ai(messages, stream=False, api_url=au, api_key=ak, model=m)
    raw = raw if isinstance(raw, str) else str(raw)

    data = _parse_json(raw)
    items = []
    if isinstance(data, list):
        for row in data:
            if isinstance(row, dict):
                items.append({
                    "orig": str(row.get("orig", "")),
                    "trans": str(row.get("trans", "")),
                    "desc": str(row.get("desc", "")),
                })

    # 兜底：解析失败或数量不足，用原文补足，避免面板少条目
    orig_texts = [b.get("text", "").strip() for b in blocks if b.get("text", "").strip()]
    while len(items) < len(orig_texts):
        items.append({"orig": orig_texts[len(items)], "trans": "", "desc": ""})
    return items
