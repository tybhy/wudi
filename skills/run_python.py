"""代码解释器 Skill —— 让 AI 写 Python 代码在安全沙箱中执行，返回运行结果。

安全措施：
- 代码写到 data/sandbox/ 临时文件
- 用 subprocess 隔离执行，超时 30 秒自动终止
- 工作目录设为 output/，代码保存的图片自动检测并返回路径
"""
skill_info = {
    "name": "运行Python代码",
    "description": (
        "当用户需要运行Python代码、计算数据、画图表时使用。"
        "传入要执行的Python代码字符串，返回代码运行输出。"
        "执行结果会明确标注成功或失败，请根据返回的执行结果回答用户，不要自己编造输出。"
        "如果代码用 matplotlib 等库保存了图片到 output/ 目录，会自动返回图片路径。"
    ),
    "icon": "🐍",
    "version": "1.1.0",
}


def run(code):
    """执行 Python 代码，返回运行输出文本。

    参数:
        code: 要执行的 Python 代码字符串

    返回:
        stdout 输出 + stderr（有错误时）+ 图片路径（如有）
    """
    import os
    import sys
    import subprocess
    import glob

    # 确定项目根目录（兼容 PyInstaller 打包）
    if getattr(sys, "frozen", False):
        _BASE_DIR = os.path.dirname(sys.executable)
    else:
        # skills/run_python.py → 上一级是项目根
        _BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    sandbox_dir = os.path.join(_BASE_DIR, "data", "sandbox")
    os.makedirs(sandbox_dir, exist_ok=True)

    output_dir = os.path.join(_BASE_DIR, "output")
    os.makedirs(output_dir, exist_ok=True)

    # 写代码到临时文件
    tmp_path = os.path.join(sandbox_dir, "_run_python_tmp.py")
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(code)

    # 记录执行前 output/ 下已有的图片（用于检测新生成的）
    img_exts = ("*.png", "*.jpg", "*.jpeg", "*.svg")
    existing_images = set()
    for ext in img_exts:
        existing_images.update(glob.glob(os.path.join(output_dir, ext)))

    # 执行（subprocess 隔离，超时 30 秒）
    try:
        result = subprocess.run(
            [sys.executable, tmp_path],
            capture_output=True, text=True, timeout=30,
            cwd=output_dir,   # 工作目录设为 output/，代码可直接保存图片
            env={
                **os.environ,
                "PYTHONIOENCODING": "utf-8",
                "MPLBACKEND": "Agg",   # matplotlib 无界面模式，避免弹窗卡死
            },
        )
        stdout = result.stdout or ""
        stderr = result.stderr or ""

        # 拼接输出
        output_parts = []
        if stdout.strip():
            output_parts.append(stdout.strip())
        if stderr.strip():
            output_parts.append(f"[标准错误流]\n{stderr.strip()}")

        if result.returncode != 0:
            output_parts.append(f"\n[进程退出码: {result.returncode}]")

        raw_output = "\n\n".join(output_parts) if output_parts else "(无标准输出)"

        # 明确标注执行状态，防止 AI 误解结果（之前 AI 会说"看起来没有输出"）
        if result.returncode == 0:
            output = f"✅ 代码执行成功（退出码 0）\n\n输出：\n{raw_output}"
        else:
            output = f"❌ 代码执行失败（退出码 {result.returncode}）\n\n{raw_output}"

        # 检测新生成的图片
        new_images = set()
        for ext in img_exts:
            new_images.update(glob.glob(os.path.join(output_dir, ext)))
        new_images -= existing_images

        if new_images:
            img_lines = []
            for p in sorted(new_images):
                # 用 Markdown 图片语法，Flet Markdown 会渲染
                # 路径用正斜杠（Markdown 标准兼容 Windows）
                fname = os.path.basename(p)
                abs_path = os.path.abspath(p).replace("\\", "/")
                img_lines.append(f"![{fname}]({abs_path})")
            output += "\n\n生成的图片：\n" + "\n".join(img_lines)

        # 截断过长输出
        if len(output) > 3000:
            output = output[:3000] + "\n...(输出过长已截断)"

        return output

    except subprocess.TimeoutExpired:
        return "执行超时（30 秒），已中断。代码可能包含死循环或等待输入。"
    except Exception as e:
        return f"执行失败：{str(e)[:200]}"
