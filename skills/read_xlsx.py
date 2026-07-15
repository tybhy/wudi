"""读 Excel 表格 Skill"""
skill_info = {"name": "读Excel表格", "description": "读取 .xlsx 文件内容，返回表格数据", "icon": "📊", "version": "1.0.0"}

def run(file_path, sheet_name=None):
    """读取 xlsx 文件，返回 CSV 格式文本"""
    import openpyxl
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    result = []
    sheets = [sheet_name] if sheet_name else wb.sheetnames
    for sn in sheets:
        ws = wb[sn]
        result.append(f"=== 工作表：{sn} ===")
        for row in ws.iter_rows(values_only=True):
            line = ",".join(str(c) if c is not None else "" for c in row)
            result.append(line)
    wb.close()
    return "\n".join(result[:200])  # 限制最大 200 行
