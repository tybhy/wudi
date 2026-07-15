"""Phase 2 控制台测试入口：启动翻译浮窗 + 全局热键。

用法：
    python translator/run_panel.py                  # 真实模式，Ctrl+Shift+T 触发
    python translator/run_panel.py --mock           # 假数据（不调 OCR / DeepSeek，验证面板外观）

说明：
    tkinter 在主线程跑 mainloop（最稳，窗口必出现）。热键在 keyboard 后台线程触发。
    若窗口仍不出现，终端会打印 traceback，请把报错发我。

真实模式需要：
    1) pip install -r translator/requirements.txt（默认 vision 模式只需 mss / keyboard，无需 easyocr）
    2) 在「无敌AI」设置里填好 DeepSeek API Key（直接复用无敌当前的 flash 模型）
"""

import argparse
import os
import sys
import threading

# 把项目根目录加进 sys.path，保证能 import ai_client / database
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from translator.controller import TranslatorController


def main():
    parser = argparse.ArgumentParser(description="翻译插件 面板+热键")
    parser.add_argument("--mock", action="store_true", help="使用假数据，不调用 OCR / DeepSeek")
    parser.add_argument("--langs", default="en,ja", help="OCR 识别语言（逗号分隔），默认 en,ja")
    parser.add_argument("--hotkey", default="ctrl+shift+t", help="全局热键组合")
    parser.add_argument("--mode", default="vision", choices=["ocr", "vision"],
                        help="vision=整图发DeepSeek视觉模型(默认,最像App最不散)；ocr=本地识别(精确框,需装easyocr)")
    args = parser.parse_args()

    langs = [x.strip() for x in args.langs.split(",") if x.strip()]
    ctrl = TranslatorController(hotkey=args.hotkey, langs=langs,
                                mode=args.mode, mock=args.mock)

    # 浮窗关闭事件：点 × 时置位，主线程据此退出整个程序
    closed = threading.Event()
    ctrl.panel.on_close = lambda: closed.set()

    if args.mock:
        # mock 模式：主线程构建窗口，mainloop 启动前同步渲染假数据，窗口必出现
        from translator import pipeline

        def render():
            if args.mode == "vision":
                blocks, items = pipeline.vision_stage(None, langs, mock=True)
                image = pipeline.capture_screen(mock=True)
            else:
                image = pipeline.capture_screen(mock=True)
                blocks = pipeline.ocr_screen(image, langs, mock=True)
                items = pipeline.mock_items()
            # 窗口首次 <Map> 后由 panel 同步调用本函数，此时几何已确定，直接画全
            ctrl.panel.render_now(image, blocks, items)

        print(f"[翻译] mock 模式（{args.mode}）即将显示浮窗：背景=模拟截图，红框标 1234，右侧列译文。点 × 退出")
        ctrl.panel.run_sync(render)
    else:
        # 真实模式：主线程跑 tkinter mainloop，热键在 keyboard 后台线程触发
        ctrl.run_sync()

    # 窗口关闭（点×）后才会走到这里
    ctrl.stop()
    print("\n[翻译] 已退出")


if __name__ == "__main__":
    main()
