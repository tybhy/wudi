"""读 PDF 文件 Skill"""
skill_info = {"name": "读PDF文件", "description": "读取 PDF 文件的文字内容，返回纯文本", "icon": "📕", "version": "1.0.0"}

def run(file_path):
    """读取 PDF 文件，返回全部页面文字"""
    import pdfplumber
    text_parts = []
    with pdfplumber.open(file_path) as pdf:
        for i, page in enumerate(pdf.pages):
            page_text = page.extract_text()
            if page_text:
                text_parts.append(f"--- 第{i+1}页 ---\n{page_text}")
    return "\n\n".join(text_parts)
