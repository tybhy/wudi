"""读写剪贴板 Skill"""
skill_info = {"name": "剪贴板", "description": "读取或写入系统剪贴板内容", "icon": "📋", "version": "1.0.0"}

def run(action="read", text=None):
    """action: 'read' 读取剪贴板内容；'write' 写入文字到剪贴板"""
    import pyperclip
    if action == "read":
        content = pyperclip.paste()
        return f"剪贴板内容：\n{content}" if content else "剪贴板为空"
    elif action == "write" and text:
        pyperclip.copy(text)
        return f"已写入剪贴板：{text[:50]}..."
    return "用法：action='read' 或 action='write' + text='内容'"
