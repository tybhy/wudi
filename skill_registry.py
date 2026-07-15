"""无敌 AI — Skill 注册与执行

自动扫描 skills/ 目录下的所有 .py 文件，提取 skill_info（技能信息）字典和 run（执行函数），
生成 OpenAI Function Calling 格式的 tools 定义。
"""

import os
import sys
import importlib
import inspect
import json
import logger
import skill_sandbox

SKILLS_DIR = "skills"


class SkillRegistry:
    """技能注册中心：发现、加载、执行 Skill"""

    def __init__(self):
        self._skills = {}       # name → {info, run_fn, params}
        self._loaded = False

    # ---------- 发现 & 加载 ----------

    def load_all(self):
        """扫描 skills/ 目录，加载所有 Skill 模块"""
        if self._loaded:
            return
        self._loaded = True

        if not os.path.isdir(SKILLS_DIR):
            return

        # 临时把 skills/ 加入 sys.path，方便 importlib 导入
        if SKILLS_DIR not in sys.path:
            sys.path.insert(0, SKILLS_DIR)

        for filename in sorted(os.listdir(SKILLS_DIR)):
            if not filename.endswith(".py") or filename.startswith("_"):
                continue
            module_name = filename[:-3]  # 去掉 .py
            self._load_one(module_name)

    def _load_one(self, module_name):
        """加载单个 Skill 模块"""
        try:
            mod = importlib.import_module(module_name)
            skill_info = getattr(mod, "skill_info", None)
            run_fn = getattr(mod, "run", None)

            if not skill_info or not run_fn:
                return

            params = self._infer_params(run_fn, skill_info)

            self._skills[module_name] = {
                "info": skill_info,
                "run": run_fn,
                "params": params,
            }
        except Exception as e:
            lg = logger.get_logger()
            lg.warning(f"加载 Skill [{module_name}] 失败: {e}")

    # ---------- 参数推断 ----------

    def _infer_params(self, run_fn, skill_info):
        """从 run() 函数签名自动推断参数 schema"""
        # 如果 skill_info 里手写了 parameters，直接用它
        if skill_info.get("parameters"):
            return skill_info["parameters"]

        sig = inspect.signature(run_fn)
        properties = {}
        required = []

        for name, param in sig.parameters.items():
            anno = param.annotation
            ptype = "string"  # 默认类型
            if anno is not inspect.Parameter.empty:
                ptype = self._map_type(anno)
            prop = {"type": ptype}
            # 类型是 integer/number 时给 AI 更好理解
            if ptype == "integer":
                prop["description"] = f"{name}（整数）"
            elif ptype == "number":
                prop["description"] = f"{name}（数字）"
            if name in ("query", "file_path", "output_path", "content", "text",
                        "image_paths", "data", "action"):
                prop["description"] = name  # 参数名本身足够说明
            properties[name] = prop

            if param.default is inspect.Parameter.empty:
                required.append(name)

        return {
            "type": "object",
            "properties": properties,
            "required": required,
        }

    @staticmethod
    def _map_type(anno):
        """Python 类型 → JSON Schema 类型"""
        if anno is int:
            return "integer"
        if anno is float:
            return "number"
        if anno is bool:
            return "boolean"
        return "string"

    # ---------- 导出 OpenAI tools 格式 ----------

    def get_tools(self, disabled=None):
        """返回 OpenAI Function Calling 格式的 tools 列表"""
        if not self._loaded:
            self.load_all()

        disabled = disabled or []
        tools = []
        for name, skill in self._skills.items():
            if name in disabled:
                continue
            info = skill["info"]
            tools.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": info.get("description", ""),
                    "parameters": skill["params"],
                },
            })
        return tools

    def get_tool_descriptions(self):
        """返回给 AI 看的工具简介文本（拼进系统提示词）"""
        if not self._loaded:
            self.load_all()
        lines = []
        for name, skill in self._skills.items():
            info = skill["info"]
            lines.append(f"- {name}：{info.get('description', '')}")
        return "\n".join(lines)

    # ---------- 执行 ----------

    def execute(self, name, timeout=60, **kwargs):
        """执行一个 Skill，返回文本结果

        - 先用 inspect 校验参数，给出友好的参数错误提示
        - 再通过安全沙箱执行：带超时保护，避免第三方 .py 卡死主流程
        """
        if not self._loaded:
            self.load_all()

        skill = self._skills.get(name)
        if not skill:
            return f"错误：Skill '{name}' 不存在"

        run_fn = skill["run"]
        # 先做参数校验，参数不匹配时给出有用提示（保持原体验）
        try:
            inspect.signature(run_fn).bind(**kwargs)
        except TypeError as e:
            sig = inspect.signature(run_fn)
            return f"参数错误：{e}。正确用法：{name}({sig})"

        # 通过安全沙箱执行（超时 + 异常捕获 + 结果截断）
        return skill_sandbox.run_with_safety(name, run_fn, kwargs, timeout=timeout)


# 模块级单例
_registry: SkillRegistry | None = None


def get_registry() -> SkillRegistry:
    """获取 SkillRegistry 单例"""
    global _registry
    if _registry is None:
        _registry = SkillRegistry()
        _registry.load_all()
    return _registry
