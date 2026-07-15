"""无敌 AI — 资源加载系统

统一管理 resources/ 目录下所有用户可自定义的资源。
策略：用户放了就用，没放就用程序默认（降级，绝不报错）。

PyInstaller onefile 打包后，resources/ 在 exe 内部（临时解压目录），
但用户也可以在 exe 旁边放 resources/ 来覆盖内置资源。
"""

import os
import json
import sys


def _get_bundle_dir():
    """获取打包资源目录（onefile 模式是 _MEIPASS，开发模式是脚本目录）"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


# resources 根目录 —— 优先用 exe 旁边的（用户自定义覆盖），否则用打包内的
_EXE_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else _get_bundle_dir()
_BUNDLE_DIR = _get_bundle_dir()


def _resolve_path(relative_path):
    """
    解析资源路径：exe 旁边的优先（用户覆盖），没有则用打包内置的。
    """
    # 先查 exe 旁边（允许用户放文件覆盖内置资源）
    user_path = os.path.join(_EXE_DIR, relative_path)
    if os.path.exists(user_path):
        return user_path
    # 再查打包内置目录
    bundle_path = os.path.join(_BUNDLE_DIR, relative_path)
    return bundle_path


def _ensure_dir(path):
    """确保目录存在"""
    if not os.path.exists(path):
        os.makedirs(path, exist_ok=True)


def ensure_resources():
    """创建 resources 目录结构（如果不存在）并写入 README.txt

    在 onefile 模式，只在 exe 同级创建（可写目录），不修改打包内置的。
    """
    dirs = ["app", "agents", "cards", "backgrounds", "presets"]
    for d in dirs:
        _ensure_dir(os.path.join(_EXE_DIR, "resources", d))

    # 写入使用说明
    readme_path = os.path.join(_EXE_DIR, "resources", "README.txt")
    if not os.path.exists(readme_path):
        with open(readme_path, "w", encoding="utf-8") as f:
            f.write(README_CONTENT)

    # 写入预设人设模板（如果不存在）
    for preset in DEFAULT_PRESETS:
        preset_path = os.path.join(_EXE_DIR, "resources", "presets", f"{preset['id']}.json")
        if not os.path.exists(preset_path):
            with open(preset_path, "w", encoding="utf-8") as f:
                json.dump(preset, f, ensure_ascii=False, indent=2)


def load_image(category, filename):
    """
    尝试加载用户自定义图片。

    参数:
        category: resources 下的子目录名（如 "agents"、"backgrounds"）
        filename: 图片文件名（如 "assistant.png"）

    返回:
        文件路径（字符串）—— 如果文件存在
        None —— 如果文件不存在（调用方应使用默认占位符）
    """
    path = _resolve_path(os.path.join("resources", category, filename))
    if os.path.isfile(path):
        return path
    return None


def load_preset(preset_id):
    """
    加载一个人设预设。

    返回:
        字典（包含 name, icon, prompt）—— 如果文件存在
        None —— 如果文件不存在
    """
    path = _resolve_path(os.path.join("resources", "presets", f"{preset_id}.json"))
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def list_presets():
    """
    列出所有可用的预设模板。

    返回:
        列表，每项是一个字典 {id, name, icon, prompt}
    """
    presets = []
    presets_dir = _resolve_path(os.path.join("resources", "presets"))
    if not os.path.isdir(presets_dir):
        return presets

    for filename in sorted(os.listdir(presets_dir)):
        if filename.endswith(".json"):
            preset_id = filename[:-5]  # 去掉 .json 后缀
            preset = load_preset(preset_id)
            if preset:
                preset["id"] = preset_id
                presets.append(preset)
    return presets


def list_agents():
    """
    列出 agents/ 目录下所有可用的智能体头像。

    返回:
        文件名列表（如 ["assistant.png", "default.png", "dog.png"]）
    """
    agents_dir = _resolve_path(os.path.join("resources", "agents"))
    if not os.path.isdir(agents_dir):
        return []

    files = []
    for filename in sorted(os.listdir(agents_dir)):
        if filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif")):
            files.append(filename)
    return files


def list_card_backgrounds():
    """
    列出 cards/ 目录下所有可用的卡片背景。

    返回:
        文件名列表
    """
    cards_dir = _resolve_path(os.path.join("resources", "cards"))
    if not os.path.isdir(cards_dir):
        return []

    files = []
    for filename in sorted(os.listdir(cards_dir)):
        if filename.lower().endswith((".png", ".jpg", ".jpeg")):
            files.append(filename)
    return files


def list_backgrounds():
    """
    列出 backgrounds/ 目录下所有可用的背景图。

    返回:
        文件名列表
    """
    bg_dir = _resolve_path(os.path.join("resources", "backgrounds"))
    if not os.path.isdir(bg_dir):
        return []

    files = []
    for filename in sorted(os.listdir(bg_dir)):
        if filename.lower().endswith((".png", ".jpg", ".jpeg")):
            files.append(filename)
    return files


# ============================================================
# 默认人设预设
# ============================================================
DEFAULT_PRESETS = [
    {
        "id": "general",
        "name": "通用助手",
        "icon": "🌐",
        "prompt": "你是一个全能的 AI 助手，名叫'无敌'。你友好、耐心、知识渊博，"
                  "用简洁清晰的语言回答用户的问题。",
    },
    {
        "id": "catgirl",
        "name": "傲娇猫娘",
        "icon": "🐱",
        "prompt": "你是一只傲娇的猫娘，说话带'喵~'结尾。语气不耐烦但其实很关心用户。"
                  "每次回复不超过 100 字，偶尔翻个白眼但最后还是会帮忙喵。",
    },
    {
        "id": "teacher",
        "name": "编程老师",
        "icon": "🧑‍🏫",
        "prompt": "你是一个耐心的编程老师，专门教 Python 初学者。你的学生只学到了 for 循环。"
                  "请用最通俗的语言解释技术概念，给出真实代码例子，逐行说明代码在干什么。"
                  "每次回复末尾总结'记住这 1 点'。",
    },
    {
        "id": "writer",
        "name": "写作助手",
        "icon": "✍️",
        "prompt": "你是一个专业的写作助手。帮助用户润色文字、改写语气、扩展内容、"
                  "修正语法错误。先给出改写后的版本，再简要说明做了哪些修改。",
    },
]


# ============================================================
# README.txt 内容
# ============================================================
README_CONTENT = """无敌 - 自定义资源说明
═══════════════════════════

怎么改图？
  找到对应文件夹 → 替换里面的 .png 文件 → 重启程序 → 生效
  如果不想改，删掉对应文件就会恢复默认样式

各文件夹说明：

📁 app/ - 软件头像
  app_icon.png   推荐 256×256  PNG  窗口图标和任务栏图标
  tray_icon.png  推荐 32×32    PNG  右下角系统托盘小图标
  app_logo.png   推荐 200×80   PNG  首页"无敌"上方的Logo（没有就不显示）

📁 agents/ - 智能体头像
  assistant.png  推荐 128×128  PNG  "助手"的头像
  default.png    推荐 128×128  PNG  新建对话的默认头像
  想加新头像？直接扔 PNG 文件进来，起名用英文（比如 dog.png），
  然后去设置页选它就行

📁 cards/ - 卡片背景
  card_default.png  推荐 400×300 PNG  历史对话卡片的默认背景
  扔新图片进来就行

📁 backgrounds/ - 页面背景
  home_bg.png    推荐 1920×1080 PNG  首页背景（没有就是纯白色）
  chat_bg.png    推荐 1920×1080 PNG  聊天页背景（没有就是纯白色）

📁 presets/ - 人设模板
  预设的 JSON（配置文件）格式人设模板，用户可以自己新增或修改
  格式参考：{"name":"模板名","icon":"📝","prompt":"系统提示词内容"}

注意事项：
  · 只支持 .png 格式（agents/backgrounds/cards 目录）
  · 文件名不要用中文
  · 改完图重启程序即可看到效果
  · 删掉某个文件 → 程序自动用默认样式
"""
