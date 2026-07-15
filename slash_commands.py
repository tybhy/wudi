"""无敌 AI — 斜杠指令（Slash Commands）

在输入框敲 / 开头的指令，一键触发特定任务。
支持三类指令：
  - wrap：提示词包装（/列表 /表格 /大纲 /脑图 /代码 /解释 /审查 /正则）
  - skill：直接调用已注册技能（/web_search /get_time /read_pdf 等）
  - action：特殊动作（/标题 自动起标题）

用法：在 chat_component.send_message() 里调 parse_slash(text) 拦截。
每条指令支持「中文命令 + 拼音首字母别名」双轨：
  /列表  和  /lb  效果相同
"""

# ================================================================
# 固定指令表（wrap + action 类）
# ================================================================

BUILTIN_COMMANDS = {
    # === 格式转换类 ===
    "列表": {
        "alias": "lb",
        "desc": "整理成要点列表",
        "type": "wrap",
        "prefix": "请把以下内容整理成要点列表（用 • 标记每一条）：\n\n",
    },
    "表格": {
        "alias": "bg",
        "desc": "整理成 Markdown 表格",
        "type": "wrap",
        "prefix": "请把以下内容整理成 Markdown 表格：\n\n",
    },
    "大纲": {
        "alias": "dg",
        "desc": "生成层级大纲",
        "type": "wrap",
        "prefix": "请为以下内容生成层级大纲（1. 1.1 1.1.1 格式）：\n\n",
    },
    "脑图": {
        "alias": "nt",
        "desc": "生成脑图格式（缩进列表）",
        "type": "wrap",
        "prefix": "请把以下内容整理成 Markdown 缩进列表（思维导图格式，用缩进表示层级）：\n\n",
    },
    # === 代码类 ===
    "代码": {
        "alias": "dm",
        "desc": "用 Python 实现并加注释",
        "type": "wrap",
        "prefix": "请用 Python 实现以下需求，加中文注释：\n\n",
    },
    "解释": {
        "alias": "js",
        "desc": "逐行解释代码",
        "type": "wrap",
        "prefix": "请逐行解释以下代码的含义：\n\n",
    },
    "审查": {
        "alias": "sc",
        "desc": "代码审查",
        "type": "wrap",
        "prefix": "请审查以下代码，找出潜在 bug 并给出改进建议：\n\n",
    },
    "正则": {
        "alias": "zz",
        "desc": "生成正则表达式",
        "type": "wrap",
        "prefix": "请根据以下描述生成对应的正则表达式，并逐段解释其含义：\n\n",
    },
    # === 对话管理类 ===
    "标题": {
        "alias": "bt",
        "desc": "自动给对话起标题",
        "type": "action",
    },
}


def get_all_commands():
    """获取所有可用指令（固定指令 + 已注册技能），用于 / 查表浮层展示。

    返回列表，每项含 name / alias / desc / type。
    """
    commands = []
    # 固定指令
    for name, info in BUILTIN_COMMANDS.items():
        commands.append({
            "name": name,
            "alias": info.get("alias", ""),
            "desc": info["desc"],
            "type": info["type"],
        })
    # 动态技能（从 skill_registry 获取）
    try:
        from skill_registry import get_registry
        registry = get_registry()
        for skill_name, skill in registry._skills.items():
            info = skill["info"]
            commands.append({
                "name": skill_name,
                "alias": "",
                "desc": info.get("description", "")[:50],
                "type": "skill",
            })
    except Exception:
        pass
    return commands


def parse_slash(text):
    """解析斜杠指令。

    在 chat_component.send_message() 开头调用。

    返回值：
    - ("wrap", new_text)    : 提示词包装类，用 new_text 替换原 text 继续走原发送逻辑
    - ("skill", skill_name, kwargs) : 技能触发类，调用方执行 skill_registry.execute(skill_name, **kwargs)
    - ("action", action_name)        : 特殊动作类，调用方自行处理
    - ("error", error_msg)            : 未知指令或参数错误，调用方 SnackBar 提示
    - None                            : 不是斜杠指令（不以 / 开头），原样处理
    """
    if not text.startswith("/"):
        return None

    # 去掉 / 前缀，按空格拆分指令名和参数文本
    body = text[1:]
    parts = body.split(None, 1)
    if not parts or not parts[0]:
        return ("error", "请在 / 后面输入指令名称（输入 / 查看可用指令）")

    cmd_name = parts[0]
    arg_text = parts[1].strip() if len(parts) > 1 else ""

    # 1. 查固定指令表（按名称或别名匹配）
    for name, info in BUILTIN_COMMANDS.items():
        if cmd_name == name or cmd_name == info.get("alias"):
            if info["type"] == "wrap":
                if not arg_text:
                    return ("error", f"/{name} 需要后面跟上内容，例如：/{name} 你的内容")
                return ("wrap", info["prefix"] + arg_text)
            elif info["type"] == "action":
                return ("action", name)

    # 2. 查 skill_registry（直接 /技能名 触发）
    try:
        from skill_registry import get_registry
        registry = get_registry()
        if cmd_name in registry._skills:
            kwargs, err = _parse_skill_args(cmd_name, arg_text, registry)
            if err:
                return ("error", err)
            return ("skill", cmd_name, kwargs)
    except Exception:
        pass

    # 3. 未匹配任何指令
    return ("error", f"未知指令：/{cmd_name}（输入 / 查看可用指令）")


def _parse_skill_args(skill_name, arg_text, registry):
    """根据技能参数定义，把 arg_text 解析成 kwargs。

    返回 (kwargs, error_msg)：
    - 成功：(kwargs_dict, None)
    - 失败：(None, error_string)
    """
    skill = registry._skills[skill_name]
    params = skill["params"]
    properties = params.get("properties", {})
    required = params.get("required", [])

    # --- 无参数技能（如 get_time）---
    if not properties:
        if required:
            return None, f"/{skill_name} 需要参数但无法解析"
        return {}, None

    # --- 单参数技能（最常见，如 web_search 的 query）---
    if len(required) <= 1:
        if required and arg_text:
            # 有 1 个必填参数，arg_text 直接传
            return {required[0]: arg_text}, None
        elif not required and arg_text and len(properties) == 1:
            # 无必填参数但用户传了值，且只有一个可选参数
            param_name = list(properties.keys())[0]
            return {param_name: arg_text}, None
        elif not required:
            # 无必填参数，用户也没传值
            return {}, None
        else:
            # 有必填参数但用户没传值
            return None, f"/{skill_name} 需要参数：{required[0]}"

    # --- 多参数技能：解析 key=value 格式 ---
    import shlex
    try:
        tokens = shlex.split(arg_text)
    except Exception:
        return None, f"/{skill_name} 参数格式错误"

    kwargs = {}
    for token in tokens:
        if "=" in token:
            k, v = token.split("=", 1)
            if k in properties:
                ptype = properties[k].get("type", "string")
                try:
                    if ptype == "integer":
                        kwargs[k] = int(v)
                    elif ptype == "number":
                        kwargs[k] = float(v)
                    elif ptype == "boolean":
                        kwargs[k] = v.lower() in ("true", "1", "yes", "是")
                    else:
                        kwargs[k] = v
                except ValueError:
                    return None, f"参数 {k} 的值 '{v}' 无法转为 {ptype}"

    # 检查必填参数是否都填了
    missing = [r for r in required if r not in kwargs]
    if missing:
        return None, f"/{skill_name} 缺少必填参数：{', '.join(missing)}"

    return kwargs, None
