"""把空间上接近的 OCR 碎片合并成连贯文字块。

解决"截个图几百个分开翻译"的问题：
easyocr 会把一段 UI 文字拆成很多小碎片（比如一个按钮拆成 3 块），
直接逐个翻译既碎又费调用。这里按「同一行 / 位置相邻」做贪心归组，
把紧密相关文字合并成一条，条目数能降一个量级，翻译也更连贯。

bbox 统一用 4 点格式：[[x1,y1],[x2,y1],[x2,y2],[x1,y2]]
"""


def cluster_blocks(blocks, gap_x=45, gap_y=25, line_ratio=0.6) -> list:
    """合并接近的 OCR 文字块，返回新的 blocks（text 拼接、bbox 取并集）。

    参数：
        blocks: OCR 出来的 [{text, bbox, ...}]
        gap_x / gap_y: 水平/垂直合并容忍间距（像素）
        line_ratio: 判定"同一行"的高度比例阈值
    """
    if not blocks:
        return []

    items = []
    for b in blocks:
        pts = b.get("bbox")
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        items.append({
            "src": b,
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "cx": (x1 + x2) / 2, "cy": (y1 + y2) / 2,
            "h": max(1, y2 - y1),
        })

    # 按垂直中心排序，从上到下扫描
    items.sort(key=lambda it: it["cy"])

    clusters = []
    for it in items:
        placed = False
        for c in clusters:
            # 垂直上接近（同一行）
            v_close = abs(it["cy"] - c["cy"]) < max(c["h"], it["h"]) * line_ratio + gap_y
            # 水平上有重叠或很近（同一行内的相邻词）
            h_near = not (it["x1"] > c["x2"] + gap_x or it["x2"] < c["x1"] - gap_x)
            if v_close and h_near:
                c["x1"] = min(c["x1"], it["x1"])
                c["y1"] = min(c["y1"], it["y1"])
                c["x2"] = max(c["x2"], it["x2"])
                c["y2"] = max(c["y2"], it["y2"])
                c["cx"] = (c["x1"] + c["x2"]) / 2
                c["cy"] = (c["y1"] + c["y2"]) / 2
                c["h"] = max(1, c["y2"] - c["y1"])
                c["subs"].append(it["src"])
                placed = True
                break
        if not placed:
            clusters.append({
                "x1": it["x1"], "y1": it["y1"], "x2": it["x2"], "y2": it["y2"],
                "cx": it["cx"], "cy": it["cy"], "h": it["h"],
                "subs": [it["src"]],
            })

    out = []
    for c in clusters:
        # 组内按 x 排序，保证阅读顺序正确
        c["subs"].sort(key=lambda b: min(p[0] for p in b.get("bbox", [[99999, 0]])))
        text = " ".join(b.get("text", "").strip() for b in c["subs"])
        text = " ".join(text.split())  # 折叠多余空格
        if not text:
            continue
        bbox = [
            [c["x1"], c["y1"]], [c["x2"], c["y1"]],
            [c["x2"], c["y2"]], [c["x1"], c["y2"]],
        ]
        out.append({"text": text, "bbox": bbox})
    return out
