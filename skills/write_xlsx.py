"""生成 Excel 表格 Skill"""
skill_info = {"name": "生成Excel表格", "description": "将 CSV 格式数据保存为 .xlsx 文件", "icon": "📈", "version": "1.0.0"}

def run(data, output_path):
    """data 是多行文字，每行用逗号分隔，写入 xlsx"""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    for row_text in data.strip().split("\n"):
        cells = row_text.split(",")
        ws.append(cells)
    wb.save(output_path)
    return f"Excel 表格已保存到：{output_path}"
