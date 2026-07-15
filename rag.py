"""无敌 AI — 本地知识库 RAG 管线

检索增强生成（Retrieval-Augmented Generation）的本地实现，分三步：
1. 入库（抽文本）：复用 skills/ 下的 read_pdf / read_docx / read_xlsx，
   外加直接读 .txt / .md，拿到纯文本。
2. 切分（chunk）：按段落优先、超长段落再按字数切，得到若干个片段。
3. 检索（retrieve）：用 BM25 做关键词打分（纯标准库，零额外 API），
   从数据库里该知识库的全部分块中召回 top-k 相关片段，拼进系统提示词。

设计取舍（与功能规划第四节一致）：
- MVP 走 BM25 关键词检索，不依赖任何向量化接口 / 机器学习库，
  纯本地、零成本即可跑通 demo；简历上写「实现了检索增强生成（RAG）管线」已足够。
- 中文没有空格，tokenize 时对 CJK 单字单独成词、对拉丁词按正则切分，
  这是无分词器时最简单且效果可接受的做法。

本模块只做「抽文本 / 切分 / 检索 / 拼提示词」，所有数据库读写收口在 database.py。
"""

import os
import sys
import re
import math
import json
import logger

# 把 skills/ 加入 sys.path，方便 importlib / 直接 import 已注册的 read_* 技能
SKILLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
if SKILLS_DIR not in sys.path:
    sys.path.insert(0, SKILLS_DIR)

# 各扩展名对应的「抽文本」函数（优先复用现有 Skill）
_EXTRACTORS = {
    ".pdf": ("read_pdf", "run"),
    ".docx": ("read_docx", "run"),
    ".xlsx": ("read_xlsx", "run"),
}


def _load_extractor(ext):
    """按扩展名动态导入对应的抽文本函数，返回 callable 或 None。"""
    if ext not in _EXTRACTORS:
        return None
    mod_name, fn_name = _EXTRACTORS[ext]
    try:
        import importlib
        mod = importlib.import_module(mod_name)
        return getattr(mod, fn_name, None)
    except Exception as e:
        lg = logger.get_logger()
        lg.warning(f"加载抽取器 [{mod_name}] 失败: {e}")
        return None


def extract_text(file_path):
    """把任意支持的文件转成纯文本。

    支持：.pdf（read_pdf）、.docx（read_docx）、.xlsx（read_xlsx）、
    .txt / .md（直接读）。抽取失败返回空字符串（调用方据此跳过）。
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".txt", ".md", ".text"):
        for enc in ("utf-8", "gbk", "utf-8-sig"):
            try:
                with open(file_path, "r", encoding=enc, errors="ignore") as f:
                    return f.read()
            except Exception:
                continue
        return ""
    fn = _load_extractor(ext)
    if fn is None:
        return ""
    try:
        result = fn(file_path)
        return result if isinstance(result, str) else str(result)
    except Exception as e:
        lg = logger.get_logger()
        lg.warning(f"抽取文件 [{file_path}] 失败: {e}")
        return ""


def split_text(text, chunk_size=600, overlap=80):
    """把长文本切成若干片段（chunk）。

    策略（与功能规划第四节「按段落切分」一致）：
    - 先按换行把文本切成「段落块」——真实 PDF/Word 抽取常以单换行分隔段落，
      所以单换行、空行都视为段落边界（不跨段合并，保证检索粒度足够细）。
    - 单个段落若不超过 chunk_size，整段作为 1 个片段；
    - 超长段落（如一大段没有换行的文字）再按句子边界尽量逼近 chunk_size 切，
      相邻切片保留 overlap 字重叠，避免把一句话拦腰斩断后检索不到完整信息。

    返回片段字符串列表（空文本返回空列表）。
    """
    text = (text or "").strip()
    if not text:
        return []

    # 1. 按（一个或多个）换行切成段落块
    blocks = [b.strip() for b in re.split(r"\n+", text)]
    blocks = [b for b in blocks if b]

    chunks = []
    for b in blocks:
        if len(b) <= chunk_size:
            # 普通段落：整段作为一个片段（不跨段合并，检索粒度更细）
            chunks.append(b)
            continue
        # 超长段落：按句子边界再切
        sentences = re.split(r"(?<=[。！？!?；;\.])", b)
        piece = ""
        for s in sentences:
            if not s.strip():
                continue
            if len(piece) + len(s) > chunk_size and piece:
                chunks.append(piece.strip())
                piece = piece[-overlap:] + s if overlap else s
            else:
                piece += s
        if piece.strip():
            chunks.append(piece.strip())
    return [c for c in chunks if c.strip()]


def _tokenize(text):
    """轻量分词：拉丁/数字词按正则 \\w+ 切，CJK 单字单独成词。

    无分词器时的中英混合方案——中文按字、英文按词，BM25 才能在中英文
    关键词上都有召回。
    """
    tokens = []
    for m in re.findall(r"[A-Za-z0-9]+", text):
        tokens.append(m.lower())
    for ch in text:
        o = ord(ch)
        if (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF) \
           or (0x3040 <= o <= 0x30FF) or (0xAC00 <= o <= 0xD7AF):
            tokens.append(ch)
    return tokens


def _bm25_scores(query_tokens, docs_tokens, k1=1.5, b=0.75):
    """对 query 与一组文档做 BM25 打分，返回与 docs 等长的分数列表。"""
    n = len(docs_tokens)
    if n == 0:
        return []
    # 文档频率 df（每个词出现在多少篇文档中）
    df = {}
    for dt in docs_tokens:
        for t in set(dt):
            df[t] = df.get(t, 0) + 1
    avgdl = sum(len(dt) for dt in docs_tokens) / n
    scores = []
    for dt in docs_tokens:
        dl = len(dt)
        freq = {}
        for t in dt:
            freq[t] = freq.get(t, 0) + 1
        score = 0.0
        for qt in query_tokens:
            if qt not in df:
                continue
            f = freq.get(qt, 0)
            if f == 0:
                continue
            idf = math.log(1 + (n - df[qt] + 0.5) / (df[qt] + 0.5))
            score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / avgdl))
        scores.append(score)
    return scores


def retrieve(kb_id, query, top_k=4):
    """单知识库混合检索（BM25 关键词 + 向量语义，RRF 融合）。保留向后兼容入口。

    返回列表，每项是 {"content", "source", "chunk_index", "score", "meta"}。
    """
    return _retrieve_one(kb_id, query, top_k)


def _rrf(score_lists, k=60):
    """倒数排名融合（Reciprocal Rank Fusion）：把多路分数排名合并成一路。

    某一路全为 0 时不参与，避免低质量排名污染结果（例如无向量的旧数据）。
    """
    if not score_lists:
        return []
    n = len(score_lists[0])
    fused = [0.0] * n
    for sl in score_lists:
        if not sl or max(sl) <= 0:
            continue
        order = sorted(range(n), key=lambda i: sl[i], reverse=True)
        for rank, i in enumerate(order):
            fused[i] += 1.0 / (k + rank + 1)
    return fused


def _hybrid_scores(rows, query):
    """对一组 chunk 行 (content, source, meta, emb_blob) 做混合打分，返回 fused 分数列表。"""
    import embeddings
    import logger
    n = len(rows)
    if n == 0:
        return []
    # 第一路：BM25 关键词
    q_tokens = _tokenize(query or "")
    bm25 = [0.0] * n
    if q_tokens:
        docs_tokens = [_tokenize(r[0]) for r in rows]
        bm25 = _bm25_scores(q_tokens, docs_tokens)
    # 第二路：向量语义
    vec_scores = [0.0] * n
    if embeddings.is_available():
        try:
            q_vec = embeddings.embed(query, is_query=True)
            for i, r in enumerate(rows):
                blob = r[3]
                if blob:
                    d_vec = embeddings.unpack_vector(blob)
                    if d_vec:
                        vec_scores[i] = embeddings.cosine(q_vec, d_vec)
        except Exception as e:
            logger.get_logger().warning(f"向量检索失败，仅用 BM25：{e}")
    return _rrf([bm25, vec_scores])


def _retrieve_one(kb_id, query, top_k=4):
    """单知识库：取全部分块混合打分，返回 top_k（每项含 chunk_index/score/meta）。"""
    import database
    rows = database.get_kb_chunks_with_embedding(kb_id)
    if not rows:
        return []
    fused = _hybrid_scores(rows, query)
    ranked = sorted(range(len(fused)), key=lambda i: fused[i], reverse=True)
    out = []
    for i in ranked[:top_k]:
        if fused[i] <= 0:
            continue
        content, source, meta, _ = rows[i]
        out.append({
            "content": content,
            "source": source or "未知来源",
            "chunk_index": i,
            "score": round(fused[i], 4),
            "meta": meta,
        })
    return out


def retrieve_multi(kb_ids, query, top_k=4, per_kb=4):
    """跨多个知识库混合检索：对每个库分别做混合检索，跨库按 fused 分数合并取 top_k。

    相比「先各库硬凑再拼」，本实现让每个库的候选带 fused 分数，跨库统一排序，
    跨库相关性才可比、不会混入弱相关片段；同时天然支持语义向量路。
    返回项额外带 kb_id 字段（chat_component 调用此函数做多库问答）。
    模型缺失时自动退回纯 BM25，不报错。
    """
    if not kb_ids:
        return []
    all_cands = []
    for kid in kb_ids:
        try:
            for c in _retrieve_one(kid, query, per_kb):
                c2 = dict(c)
                c2["kb_id"] = kid
                all_cands.append(c2)
        except Exception:
            # 某个库读取失败不阻断其它库
            continue
    if not all_cands:
        return []
    all_cands.sort(key=lambda c: c.get("score", 0), reverse=True)
    return all_cands[:top_k]


def build_rag_context(retrieved):
    """把召回的片段拼成一段「系统提示词」文本，注入到 AI 的系统消息里。"""
    if not retrieved:
        return ""
    parts = []
    for idx, item in enumerate(retrieved, 1):
        src = item.get("source", "")
        parts.append(f"【资料片段 {idx}】（来源：{src}）\n{item['content']}")
    joined = "\n\n".join(parts)
    return (
        "下面是用户上传到「本地知识库」的资料片段，请严格基于这些资料回答用户的问题；"
        "如果资料里没有相关信息，请如实说明「资料中未提及」，不要编造。\n\n"
        f"{joined}"
    )


def ingest_file(kb_id, file_path):
    """把一个文件入库到指定知识库：抽文本 → 切分 →（向量化）→ 写库（同一来源先清旧数据）。

    返回 (num_chunks, num_chars)；抽取失败或无可切文本时返回 (0, 0)。
    语义向量在入库时一次性算好，随分块写入 embedding 列；模型缺失或失败时不阻断入库。
    """
    import database
    import embeddings
    import logger
    if not os.path.exists(file_path):
        return (0, 0)
    source = os.path.basename(file_path)
    text = extract_text(file_path)
    if not text.strip():
        return (0, 0)
    chunks = split_text(text)
    if not chunks:
        return (0, 0)
    # 语义向量化（可选；模型缺失或失败时不阻断入库）
    embeds = None
    if embeddings.is_available():
        try:
            embeds = [embeddings.pack_vector(embeddings.embed(c, is_query=False))
                      for c in chunks]
        except Exception as e:
            logger.get_logger().warning(f"分块向量化失败，仅存文本：{e}")
            embeds = None
    # 同来源再上传 = 覆盖更新：先删旧的该文件分块
    database.delete_kb_chunks_for_source(kb_id, source)
    rows = [(c, source, {}, embeds[idx] if embeds else None)
            for idx, c in enumerate(chunks)]
    database.add_kb_chunks(kb_id, rows)
    total_chars = sum(len(c) for c in chunks)
    return (len(chunks), total_chars)
