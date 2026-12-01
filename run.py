"""PyCharm / IDE 一键运行入口。

在项目里右键本文件 → Run 'run'，即可启动服务并打开 http://127.0.0.1:8765。
等价于命令行 `python -m app`，但不需要配置 Module name。

从 Dock 启动的 PyCharm 常不继承 shell 的 PATH，这里会按需补上 Homebrew
的 bin 目录，确保能找到本机安装的 yt-dlp / FFmpeg / FFprobe。
"""

from __future__ import annotations

import uvicorn

from app.config import CONFIG, ensure_cli_on_path
from app.main import app


def main() -> None:
    added = ensure_cli_on_path()
    print(f"yt-dlp Dashboard 已启动：http://{CONFIG.host}:{CONFIG.port}（仅本机可访问）")
    if added:
        print(f"已补充命令行 PATH：{', '.join(added)}（用于定位 yt-dlp / FFmpeg）")
    uvicorn.run(
        app,
        host=CONFIG.host,
        port=CONFIG.port,
        access_log=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
