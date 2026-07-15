# -*- coding: utf-8 -*-
"""无敌 AI — 本地向量化（embedding）模块

把文本转成向量，供知识库做「语义检索」（混合 BM25 关键词 + 向量语义）。
- 用本地 ONNX 中文向量模型（Xenova/bge-small-zh-v1.5），纯本地、离线、无需联网。
- 不引入 torch；推理用 onnxruntime（CPU）。向量运算用纯 Python，不依赖 numpy。
- 模型文件放在 resources/embedding/，由 build.spec 随 resources 整体打进 exe，
  发给别人后别人无需再单独下载任何东西。

对外接口：
    embeddings.is_available()          模型是否就位（决定是否启用语义检索）
    embeddings.embed(text, is_query)   文本 -> list[float]（已 L2 归一化）
    embeddings.pack_vector(vec)         list[float] -> bytes（存数据库）
    embeddings.unpack_vector(blob)      bytes -> list[float]
    embeddings.cosine(a, b)             余弦相似度（向量已归一化，即点积）
"""

import os
import sys
import math
import struct

# ===== 资源定位：优先 exe 旁边（用户覆盖），否则打包内置（_MEIPASS）=====
def _bundle_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


_EMBED_DIR = os.path.join(_bundle_dir(), "resources", "embedding")

# bge 系列参数（与模型一致）
_MAX_LENGTH = 512
_QUERY_PREFIX = "为这个句子生成表示以用于检索："

# 全局缓存（懒加载，避免启动就占内存）
_session = None
_tokenizer = None
_dim = None
_load_error = None


def is_available():
    """模型文件是否就位（决定是否启用语义检索）。"""
    if not os.path.exists(os.path.join(_EMBED_DIR, "tokenizer.json")):
        return False
    for name in ("onnx/model_quantized.onnx", "onnx/model.onnx"):
        if os.path.exists(os.path.join(_EMBED_DIR, name)):
            return True
    return False


def _ensure_loaded():
    """懒加载模型与 tokenizer，返回是否成功。失败原因存 _load_error。"""
    global _session, _tokenizer, _dim, _load_error
    if _session is not None:
        return True
    if _load_error is not None:
        return False
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tok_path = os.path.join(_EMBED_DIR, "tokenizer.json")
        if not os.path.exists(tok_path):
            raise FileNotFoundError("缺少 tokenizer.json")
        _tokenizer = Tokenizer.from_file(tok_path)
        # 固定长度截断与补齐（bge 输入上限 512，padding 到 512 才能批量推理）
        _tokenizer.enable_truncation(max_length=_MAX_LENGTH)
        _tokenizer.enable_padding(length=_MAX_LENGTH)

        model_path = None
        for name in ("onnx/model_quantized.onnx", "onnx/model.onnx"):
            p = os.path.join(_EMBED_DIR, name)
            if os.path.exists(p):
                model_path = p
                break
        if not model_path:
            raise FileNotFoundError("缺少 onnx 模型权重")

        _session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])

        # 维度：优先读 config.json，否则跑一次空推理推断
        _dim = _try_read_dim()
        if _dim is None:
            _dim = len(_embed_once("测试", is_query=False))
        return True
    except Exception as e:
        _load_error = str(e)
        return False


def _try_read_dim():
    try:
        import json
        cfg = os.path.join(_EMBED_DIR, "config.json")
        if os.path.exists(cfg):
            with open(cfg, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d.get("hidden_size") or d.get("dim")
    except Exception:
        pass
    return None


def _encode(text, is_query):
    """文本 -> (input_ids, attention_mask, token_type_ids)，均为 Python list[int]。"""
    if is_query:
        text = _QUERY_PREFIX + text
    enc = _tokenizer.encode(text)
    type_ids = enc.type_ids if enc.type_ids else [0] * len(enc.ids)
    return enc.ids, enc.attention_mask, type_ids


def _embed_once(text, is_query):
    """单次推理：返回已 L2 归一化的 Python list[float]。"""
    input_ids, attention_mask, token_type_ids = _encode(text, is_query)
    feeds = {}
    for inp in _session.get_inputs():
        name = inp.name
        if name == "input_ids":
            feeds[name] = [input_ids]
        elif name == "attention_mask":
            feeds[name] = [attention_mask]
        elif name == "token_type_ids":
            feeds[name] = [token_type_ids]
    outs = _session.run(None, feeds)
    last = outs[0]
    # onnxruntime 返回 numpy 数组：3D -> 取 [CLS]；2D(已 pooled) -> 直接取
    if getattr(last, "ndim", 0) == 3:
        vec = last[0][0]
    else:
        vec = last[0]
    vec = [float(x) for x in vec]
    return _l2_normalize(vec)


def _l2_normalize(vec):
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 0:
        return vec
    return [x / norm for x in vec]


def embed(text, is_query=False):
    """文本 -> 向量（已 L2 归一化）。模型未就位时抛 RuntimeError。"""
    if not _ensure_loaded():
        raise RuntimeError(f"语义模型未加载：{_load_error}")
    return _embed_once(text, is_query)


def pack_vector(vec):
    """list[float] -> bytes（存数据库 BLOB）。"""
    return struct.pack("<" + "f" * len(vec), *vec)


def unpack_vector(blob):
    """bytes -> list[float]。"""
    if not blob:
        return []
    n = len(blob) // 4
    return list(struct.unpack("<" + "f" * n, blob))


def cosine(a, b):
    """余弦相似度。向量已归一化，等价于点积。"""
    return sum(x * y for x, y in zip(a, b))
