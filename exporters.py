"""无敌 AI — 多格式对话导出

把对话（含全部消息）导出为常见格式：
- Markdown (.md)   纯文本，适合阅读 / 再编辑
- JSON     (.json) 结构化，适合程序再处理
- TXT      (.txt)  纯文本平铺
- Word     (.docx) 用 python-docx
- Excel    (.xlsx) 用 openpyxl（每行一条消息，含对话名列）
- PDF      (.pdf)  用 reportlab（中文靠 UnicodeCIDFont('STSong-Light')，无需额外字体文件）

对外统一入口：export_conversations(conv_ids, fmt, save_path)
缺失第三方库时返回 (False, "提示信息")，由上层 UI 友好提示。
"""

import os
import json
import database

# 支持的格式 → 默认扩展名（保存对话框用）
FORMATS = {
    "markdown": ("Markdown", ".md"),
    "json":     ("JSON",     ".json"),
    "txt":      ("纯文本",    ".txt"),
    "docx":     ("Word",     ".docx"),
    "xlsx":     ("Excel",    ".xlsx"),
    "pdf":      ("PDF",      ".pdf"),
}


def _load_conversations(conv_ids):
    """按给定 id 顺序读取对话（名称 + 全部消息）。

    返回 [(name, [(role, content, created_at), ...]), ...]
    不存在的 id 自动跳过。"""
    result = []
    with database.get_db_context() as conn:
        cur = conn.cursor()
        for cid in conv_ids:
            cur.execute("SELECT name FROM conversations WHERE id=?", (cid,))
            row = cur.fetchone()
            if not row:
                continue
            name = row[0] or "对话"
            cur.execute(
                "SELECT role, content, created_at FROM messages "
                "WHERE conversation_id=? ORDER BY id ASC",
                (cid,),
            )
            msgs = cur.fetchall()
            result.append((name, msgs))
    return result


def to_markdown(convs, path):
    blocks = []
    for name, msgs in convs:
        blocks.append(f"# {name}")
        blocks.append("")
        blocks.append(f"> 导出时间：{database.now_str()}")
        blocks.append("")
        for role, content, created_at in msgs:
            who = "用户" if role == "user" else "AI"
            blocks.append(f"## {who}（{created_at}）")
            blocks.append("")
            blocks.append(content or "")
            blocks.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(blocks))


def to_json(convs, path):
    data = {
        "exported_at": database.now_str(),
        "conversations": [
            {
                "name": name,
                "messages": [
                    {"role": role, "content": content, "created_at": created_at}
                    for role, content, created_at in msgs
                ],
            }
            for name, msgs in convs
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def to_txt(convs, path):
    lines = []
    for name, msgs in convs:
        lines.append(f"【{name}】")
        lines.append(f"（导出时间：{database.now_str()}）")
        lines.append("")
        for role, content, created_at in msgs:
            who = "用户" if role == "user" else "AI"
            lines.append(f"{who}（{created_at}）：")
            lines.append(content or "")
            lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def to_docx(convs, path):
    from docx import Document
    doc = Document()
    for name, msgs in convs:
        doc.add_heading(name, level=1)
        doc.add_paragraph(f"导出时间：{database.now_str()}")
        for role, content, created_at in msgs:
            who = "用户" if role == "user" else "AI"
            p = doc.add_paragraph()
            run = p.add_run(f"{who}（{created_at}）：")
            run.bold = True
            doc.add_paragraph(content or "")
        doc.add_paragraph("")  # 对话之间空一行
    doc.save(path)


def to_xlsx(convs, path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "对话记录"
    ws.append(["对话名称", "角色", "时间", "内容"])
    for name, msgs in convs:
        for role, content, created_at in msgs:
            who = "用户" if role == "user" else "AI"
            ws.append([name, who, created_at, content or ""])
    wb.save(path)


def to_pdf(convs, path):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    # 用内置中文字体，跨平台无需额外字体文件
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))

    styles = getSampleStyleSheet()
    style_cn = ParagraphStyle(
        "cn", parent=styles["Normal"], fontName="STSong-Light",
        fontSize=11, leading=17,
    )
    style_title = ParagraphStyle(
        "title", parent=styles["Title"], fontName="STSong-Light",
        fontSize=16, spaceAfter=8,
    )

    doc = SimpleDocTemplate(path, pagesize=A4)
    flow = []
    for name, msgs in convs:
        flow.append(Paragraph(name, style_title))
        flow.append(Paragraph(f"导出时间：{database.now_str()}", style_cn))
        flow.append(Spacer(1, 8))
        for role, content, created_at in msgs:
            who = "用户" if role == "user" else "AI"
            flow.append(Paragraph(f"<b>{who}（{created_at}）：</b>", style_cn))
            # 转义 HTML 特殊字符并保留换行
            safe = (content or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            safe = safe.replace("\n", "<br/>")
            flow.append(Paragraph(safe, style_cn))
            flow.append(Spacer(1, 6))
    doc.build(flow)


def export_conversations(conv_ids, fmt, save_path):
    """统一导出入口。

    参数：
      conv_ids   - 对话 id 列表（按顺序）
      fmt        - 见 FORMATS 的键（markdown/json/txt/docx/xlsx/pdf）
      save_path  - 目标文件完整路径
    返回：(True, None) 成功； (False, 提示信息) 失败（含缺库）。
    """
    try:
        convs = _load_conversations(conv_ids)
        if not convs:
            return False, "没有可导出的对话"
        if fmt == "markdown":
            to_markdown(convs, save_path)
        elif fmt == "json":
            to_json(convs, save_path)
        elif fmt == "txt":
            to_txt(convs, save_path)
        elif fmt == "docx":
            to_docx(convs, save_path)
        elif fmt == "xlsx":
            to_xlsx(convs, save_path)
        elif fmt == "pdf":
            to_pdf(convs, save_path)
        else:
            return False, f"不支持的格式：{fmt}"
        return True, None
    except ImportError:
        # 缺第三方库：给明确提示
        lib_map = {
            "docx": "python-docx",
            "xlsx": "openpyxl",
            "pdf": "reportlab",
        }
        need = lib_map.get(fmt, fmt)
        return False, f"导出 {FORMATS.get(fmt, (fmt,))[0]} 需要安装 {need}，请在命令行执行：pip install {need}"
    except Exception as e:  # 其它异常（写盘失败等）
        return False, f"导出失败：{str(e)[:120]}"
