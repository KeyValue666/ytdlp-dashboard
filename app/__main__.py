"""推荐启动入口：python3 -m app

host 来自配置且被强制为回环地址，关闭 access_log 以免把本机路径 / 查询串写进日志。
"""

from __future__ import annotations

import logging

import uvicorn

from .config import CONFIG, ensure_cli_on_path
from .logging import get_logger, log_event
from .main import app

_log = get_logger("app")


def main() -> None:
    added = ensure_cli_on_path()
    print(f"yt-dlp Dashboard 已启动：http://{CONFIG.host}:{CONFIG.port}（仅本机可访问）")
    if added:
        print(f"已补充命令行 PATH：{', '.join(added)}")
        log_event(_log, logging.INFO, "app.path_augmented", added=",".join(added))
    uvicorn.run(
        app,
        host=CONFIG.host,
        port=CONFIG.port,
        access_log=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
