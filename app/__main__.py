"""推荐启动入口：python3 -m app

host 来自配置且被强制为回环地址，关闭 access_log 以免把本机路径 / 查询串写进日志。
"""

from __future__ import annotations

import uvicorn

from .config import CONFIG
from .main import app


def main() -> None:
    print(f"yt-dlp Dashboard 已启动：http://{CONFIG.host}:{CONFIG.port}（仅本机可访问）")
    uvicorn.run(
        app,
        host=CONFIG.host,
        port=CONFIG.port,
        access_log=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
