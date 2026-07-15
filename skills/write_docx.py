"""生成 Word 文档 Skill"""
skill_info = {"name": "生成Word文档", "description": "将文字内容保存为 .docx 文件", "icon": "📝", "version": "1.0.0"}

def run(content, output_path):
    """将内容写入新的 docx 文件。content 可以是纯文本（按空行分段）"""
    from docx import Document
    doc = Document()
    paragraphs = content.split("\n")
    for para_text in paragraphs:
        if para_text.strip():
            doc.add_paragraph(para_text)
    doc.save(output_path)
    return f"Word 文档已保存到：{output_path}"
