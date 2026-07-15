"""翻译插件包（译球 · 悬浮截图翻译）。

现已接入无敌 AI：
  - 从无敌 AI 工作区顶部的「🧩 小应用」一行点「译球」即可启动（utils/app_launcher.py 拉起子进程）；
  - 译球的 API 地址 / API Key 复用无敌 AI 设置里的 api_url / api_key（同一 wudi.db）；
  - 译球专属配置（翻译模式 / 视觉模型名 / 演示模式）在无敌 AI 设置页「译球（悬浮翻译）」段维护。

仍可直接以独立程序运行（开发 / 验证用）：
  - translator/run_ball.py       悬浮球模式
  - translator/run_console.py    控制台模式
  - translator/run_panel.py      面板模式

依赖见 translator/requirements.txt（比主 app 多 easyocr / pywin32）。
"""

from .pipeline import run_translate

__all__ = ["run_translate"]
