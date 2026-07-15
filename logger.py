"""无敌 AI — 日志系统

安静记录运行日志，只在出错时写文件，正常情况下用户完全不知道它的存在。
保留最近 7 天日志。
"""

import logging
import os
from datetime import datetime, timedelta

LOG_DIR = os.path.join("data", "logs")


def setup_logger():
    """初始化日志系统，返回 logger 实例"""
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR, exist_ok=True)

    logger = logging.getLogger("wudi")
    logger.setLevel(logging.INFO)

    # 避免重复添加 handler
    if logger.handlers:
        return logger

    # 今天日期作为日志文件名
    today = datetime.now().strftime("%Y-%m-%d")
    log_path = os.path.join(LOG_DIR, f"{today}.log")

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.WARNING)  # 只记录 WARNING 及以上级别

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # 清理 7 天前的日志
    cleanup_old_logs()

    return logger


def cleanup_old_logs():
    """删除 7 天前的日志文件"""
    cutoff = datetime.now() - timedelta(days=7)
    if not os.path.exists(LOG_DIR):
        return
    for filename in os.listdir(LOG_DIR):
        if not filename.endswith(".log"):
            continue
        try:
            file_date = datetime.strptime(filename[:10], "%Y-%m-%d")
            if file_date < cutoff:
                os.remove(os.path.join(LOG_DIR, filename))
        except (ValueError, OSError):
            pass


def get_logger():
    """获取 logger 实例（如果还没初始化就先初始化）"""
    logger = logging.getLogger("wudi")
    if not logger.handlers:
        logger = setup_logger()
    return logger
