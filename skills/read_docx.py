"""读 Word 文档 Skill"""
skill_info = {"name": "读Word文档", "description": "读取 .docx 文件的文字内容，返回纯文本", "icon": "📄", "version": "1.0.0"}

def run(file_path):
    """读取 docx 文件，返回全部段落文字"""
    from docx import Document
    doc = Document(file_path)
    lines = []
    for para in doc.paragraphs:
        if para.text.strip():
            lines.append(para.text)
    # 也读取表格中的文字
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    lines.append(cell.text)
    return "\n".join(lines)
