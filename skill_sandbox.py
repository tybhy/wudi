"""无敌 AI — Skill 安全沙箱

包装 Skill 执行，提供超时控制、文件路径限制、异常安全捕获。
"""

import threading
import os
import sys
import logger


# 允许写入的目录（拒绝写入这些目录之外的位置）。
# 基于脚本 / exe 所在目录推算，不依赖当前工作目录（更健壮，且不受 os.chdir 影响）。
if getattr(sys, "frozen", False):
    _BASE_DIR = os.path.dirname(sys.executable)
else:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ALLOWED_WRITE_DIRS = [
    os.path.join(_BASE_DIR, "data"),
    os.path.join(_BASE_DIR, "output"),
    os.path.expanduser("~/Documents"),
]


class SkillTimeoutError(Exception):
    """Skill 执行超时"""
    pass


def run_with_safety(skill_name, run_fn, kwargs, timeout=30):
    """
    安全执行一个 Skill。

    参数:
        skill_name: Skill 名称（用于日志）
        run_fn: Skill 的 run() 函数
        kwargs: 传给 run() 的参数
        timeout: 超时秒数（默认 30 秒）

    返回:
        字符串结果，或错误信息字符串
    """
    # 路径校验：限制 Skill 只能写入允许目录（ALLOWED_WRITE_DIRS），
    # 防止恶意 / 失误的 Skill 把文件写到系统目录。校验失败直接拦截，不执行。
    for key in ("file_path", "output_path", "path", "dst", "dest"):
        if key in kwargs and kwargs[key]:
            if not validate_path(kwargs[key], mode="write"):
                return (f"安全拦截：{skill_name} 试图写入受限路径 "
                        f"「{kwargs[key]}」（仅允许写入 {', '.join(ALLOWED_WRITE_DIRS)}）")

    result_holder = [None, False]  # [result, done]

    def _run():
        try:
            result_holder[0] = run_fn(**kwargs)
        except Exception as e:
            result_holder[0] = f"执行失败：{str(e)[:200]}"
        result_holder[1] = True

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout)

    if not result_holder[1]:
        return f"执行超时（{timeout} 秒），已中断"

    lg = logger.get_logger()
    result_str = str(result_holder[0]) if result_holder[0] is not None else "(无返回内容)"
    if len(result_str) > 2000:
        result_str = result_str[:2000] + "\n...(内容过长已截断)"
    lg.info(f"Skill [{skill_name}] 执行完成，返回 {len(result_str)} 字符")
    return result_str


def validate_path(file_path, mode="write"):
    """
    检查文件路径是否安全。

    mode='write' 时：只允许写入 ALLOWED_WRITE_DIRS 内的路径。
    mode='read' 时：不做限制（用户可以读任意文件）。
    """
    if mode == "read":
        return True

    abs_path = os.path.abspath(file_path)
    for allowed in ALLOWED_WRITE_DIRS:
        allowed_abs = os.path.abspath(allowed)
        if abs_path.startswith(allowed_abs + os.sep) or abs_path == allowed_abs:
            return True
    return False
