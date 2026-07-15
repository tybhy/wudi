"""无敌 AI — 时间格式化统一入口

全项目时间字符串统一在此处理，避免散落 3+ 种写法：
- 数据库存储的是 ISO 串（如 '2026-07-14T12:21:33'）
- format_iso：'2026-07-14 12:21'（历史/记忆卡片，含日期）
- format_cn：'7月14日 12:21'（侧边栏历史列表，中文短格式）
- format_hm：'12:21'（气泡时间戳，仅时分）
"""

from datetime import datetime as _dt


def format_iso(s):
    """ISO 时间 → 'YYYY-MM-DD HH:MM'（截到分钟）。s 为空返回空串。"""
    if not s:
        return ""
    return s.replace("T", " ")[:16]


def format_cn(s):
    """ISO 时间 → 'M月D日 HH:MM'（中文短格式，侧边栏用）。
    s 非法时返回原串兜底，避免界面出现空白。"""
    if not s:
        return ""
    try:
        d = _dt.fromisoformat(s)
        return f"{d.month}月{d.day}日 {d.hour:02d}:{d.minute:02d}"
    except Exception:
        return s


def format_hm(s):
    """ISO 时间 → 'HH:MM'（仅时分，气泡时间戳用）。
    s 过短（<8）返回原串兜底。"""
    if not s:
        return ""
    return s[-8:-3] if len(s) >= 8 else s
