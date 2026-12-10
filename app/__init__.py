"""yt-dlp Dashboard —— 本机视频解析与命令生成工具（不执行下载）。"""

__version__ = "1.5.1"

# 尽早装配日志：db / state / api 在导入期就会产生日志，晚于此就丢行。
from .logging import setup_logging as _setup_logging

_setup_logging()
