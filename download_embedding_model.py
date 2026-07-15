# -*- coding: utf-8 -*-
"""无敌 AI — 语义检索模型下载脚本

把中文向量模型（Xenova/bge-small-zh-v1.5 的 ONNX 版）下载到 resources/embedding/。
- 国内用 hf-mirror 镜像，避免直连 huggingface 常失败。
- 零额外依赖（只用标准库 urllib），任何 Python 环境都能跑。
- 量化版 onnx 优先（体积小，适合打包进 exe）；失败回退 fp32 版。

用法：
    python download_embedding_model.py
下载完成后，模型就在 resources/embedding/ 下，build.spec 打包时会随 resources 整体打进 exe，
发给别人后别人无需再单独下载任何东西。
"""

import os
import urllib.request

REPO = "Xenova/bge-small-zh-v1.5"
BASE = f"https://hf-mirror.com/{REPO}/resolve/main"

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "embedding")
os.makedirs(OUT, exist_ok=True)
os.makedirs(os.path.join(OUT, "onnx"), exist_ok=True)


def get(url, dst):
    """下载单个文件；已存在且非空则跳过。返回是否成功。"""
    if os.path.exists(dst) and os.path.getsize(dst) > 1024:
        print(f"[跳过] 已存在: {os.path.relpath(dst, OUT)}")
        return True
    print(f"[下载] {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            data = r.read()
        with open(dst, "wb") as f:
            f.write(data)
        print(f"  -> {os.path.getsize(dst)} 字节")
        return True
    except Exception as e:
        print(f"[失败] {url}: {e}")
        return False


# 小文件（tokenizer / 配置）
small_files = [
    "tokenizer.json",
    "tokenizer_config.json",
    "config.json",
    "special_tokens_map.json",
]
for f in small_files:
    get(f"{BASE}/{f}", os.path.join(OUT, f))

# 模型权重：量化版优先，失败回退 fp32
quant = os.path.join(OUT, "onnx", "model_quantized.onnx")
fp32 = os.path.join(OUT, "onnx", "model.onnx")
if not get(f"{BASE}/onnx/model_quantized.onnx", quant):
    get(f"{BASE}/onnx/model.onnx", fp32)

print("\n完成。resources/embedding/ 内容：")
for root, _, files in os.walk(OUT):
    for fn in files:
        p = os.path.join(root, fn)
        print(f"  {os.path.relpath(p, OUT)}  ({os.path.getsize(p)} 字节)")
