"""获取当前时间 Skill"""
skill_info = {"name": "获取时间", "description": "获取当前日期和时间", "icon": "🕐", "version": "1.0.0"}

def run():
    from datetime import datetime
    now = datetime.now()
    weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    wd = weekdays[now.weekday()]
    return f"当前时间：{now.strftime('%Y年%m月%d日')} {wd} {now.strftime('%H:%M:%S')}"
