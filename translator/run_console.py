"""控制台试运行入口（Phase 1 验证用）。

用法：
    python translator/run_console.py            # 真实流程：截图 + OCR + DeepSeek
    python translator/run_console.py --mock     # 假数据，不调 OCR / API，验证流程
    python translator/run_console.py --langs en,ja   # 指定 OCR 语言（默认英+日）

真实流程需要：
    1) pip install -r translator/requirements.txt（默认 vision 模式只需 mss / keyboard）
    2) 在「无敌AI」设置里填好 DeepSeek API Key（直接复用无敌当前的 flash 模型）
"""

import argparse
import os
import sys
import time

# 把项目根目录加进 sys.path，保证能 import ai_client / database
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    parser = argparse.ArgumentParser(description="翻译插件 Phase1 控制台验证")
    parser.add_argument("--mock", action="store_true", help="使用假数据，不调用 OCR / DeepSeek")
    parser.add_argument("--langs", default="en,ja",
                        help="OCR 识别语言（逗号分隔），默认 en,ja（英语+日语混合）")
    parser.add_argument("--mode", default="vision", choices=["ocr", "vision"],
                        help="vision=整图发DeepSeek视觉模型(默认)；ocr=本地识别(需装easyocr)")
    args = parser.parse_args()

    # 延迟导入，避免没装依赖时直接报错
    from translator.pipeline import run_translate, format_result

    print("开始运行翻译管线...", flush=True)
    t0 = time.time()
    try:
        if not args.mock:
            # 真实模式：确保数据库已初始化（无敌AI 的配置/Key 存在里面）
            import database
            database.init_db()
        langs = [x.strip() for x in args.langs.split(",") if x.strip()]
        result = run_translate(langs=langs, mock=args.mock, mode=args.mode)
    except Exception as e:
        print(f"\n运行出错：{e}")
        if args.mock:
            print("提示：mock 模式不应报错，请检查 translator 包是否正常。")
        else:
            print("提示：真实模式需先 pip install -r translator/requirements.txt，"
                  "并在无敌AI 设置里填好 API Key。")
        sys.exit(1)

    cost = time.time() - t0
    print("\n===== 翻译结果 =====")
    print(format_result(result))
    print(f"\n耗时：{cost:.2f} 秒")


if __name__ == "__main__":
    main()
