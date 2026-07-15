"""图片转 PDF Skill"""
skill_info = {"name": "图片转PDF", "description": "将一张或多张图片合并为一个 PDF 文件", "icon": "🖼️", "version": "1.0.0"}

def run(image_paths, output_path="output.pdf"):
    """image_paths 可以是单个路径字符串，或用逗号分隔的多个路径"""
    import img2pdf
    if isinstance(image_paths, str):
        paths = [p.strip() for p in image_paths.split(",") if p.strip()]
    else:
        paths = image_paths
    if not paths:
        return "错误：未提供有效图片路径"
    with open(output_path, "wb") as f:
        f.write(img2pdf.convert(paths))
    return f"PDF 已生成：{output_path}，共 {len(paths)} 张图片"
