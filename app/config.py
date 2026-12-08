"""集中配置。

安全约定：
- 代码中不出现任何真实用户目录的绝对路径，一律用 ``~`` 动态展开。
- 服务只绑定回环地址；即使环境变量传入其它地址也会被强制纠正。
- 配置从项目根目录的可选 ``.env`` 读取（该文件已被 .gitignore 忽略）。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
STATIC_DIR = PROJECT_ROOT / "static"


def _load_dotenv(path: Path) -> None:
    """极简 .env 解析，避免引入额外依赖。已存在的环境变量优先。"""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(PROJECT_ROOT / ".env")


def _get_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return max(low, min(high, value))


def _get_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_level(name: str, default: str = "INFO") -> str:
    raw = (os.environ.get(name) or default).strip().upper()
    return raw if raw in {"DEBUG", "INFO", "WARNING", "ERROR"} else default


def _expand_roots(raw: str | None) -> tuple[Path, ...]:
    """把以 os.pathsep 分隔的根目录配置展开为去重后的绝对路径元组。"""
    if not raw:
        raw = os.pathsep.join(
            ["~/Downloads", "~/Movies", "~/Music", "~/Documents/ytdlp-dashboard"]
        )
    roots: list[Path] = []
    for item in raw.split(os.pathsep):
        item = item.strip()
        if not item:
            continue
        expanded = Path(os.path.expanduser(item)).resolve()
        if expanded not in roots:
            roots.append(expanded)
    return tuple(roots) if roots else (Path.home() / "Downloads",)


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765

    db_backend: str = "sqlite"
    db_path: Path = DATA_DIR / "settings.db"
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "ytdlp"
    mysql_password: str = ""
    mysql_database: str = "ytdlp_dashboard"

    allowed_roots: tuple[Path, ...] = field(default_factory=tuple)
    allow_any_output_dir: bool = False

    parse_timeout: int = 60
    max_output_bytes: int = 8 * 1024 * 1024
    rate_limit: int = 12
    rate_window: int = 60
    min_ytdlp_version: str = "2024.01.01"

    # 进程内缓存：解析结果只存在于内存，按 TTL 与容量淘汰；工具探测结果短缓存。
    parse_cache_ttl: int = 1800
    parse_cache_capacity: int = 20
    tools_cache_ttl: int = 300

    # 运行日志：默认只写 stderr；log_file 为空表示不落盘。
    log_level: str = "INFO"
    log_file: str = ""
    log_max_bytes: int = 2 * 1024 * 1024
    log_backups: int = 3

    # 允许的 Host / Origin 头（防 DNS rebinding 与第三方站点滥用本机服务）
    allowed_hosts: tuple[str, ...] = field(default_factory=tuple)
    allowed_origins: tuple[str, ...] = field(default_factory=tuple)

    @property
    def default_audio_dir(self) -> str:
        return str(Path.home() / "Downloads" / "ytdlp-dashboard" / "audio")

    @property
    def default_video_dir(self) -> str:
        return str(Path.home() / "Downloads" / "ytdlp-dashboard" / "video")


def load_settings() -> Settings:
    # 强制回环绑定：不接受任何来自环境变量的非回环地址。
    requested_host = os.environ.get("YTDLP_HOST", "127.0.0.1").strip()
    host = requested_host if requested_host in {"127.0.0.1", "localhost", "::1"} else "127.0.0.1"
    port = _get_int("YTDLP_PORT", 8765, 1024, 65535)

    port_suffix = f":{port}"
    allowed_hosts = tuple(
        dict.fromkeys(
            [
                f"127.0.0.1{port_suffix}",
                f"localhost{port_suffix}",
                f"[::1]{port_suffix}",
            ]
        )
    )
    allowed_origins = tuple(
        dict.fromkeys(
            [
                f"http://127.0.0.1{port_suffix}",
                f"http://localhost{port_suffix}",
            ]
        )
    )

    return Settings(
        host=host,
        port=port,
        db_backend=os.environ.get("YTDLP_DB_BACKEND", "sqlite").strip().lower(),
        db_path=Path(os.environ.get("YTDLP_DB_PATH", str(DATA_DIR / "settings.db"))).expanduser(),
        mysql_host=os.environ.get("YTDLP_MYSQL_HOST", "127.0.0.1"),
        mysql_port=_get_int("YTDLP_MYSQL_PORT", 3306, 1, 65535),
        mysql_user=os.environ.get("YTDLP_MYSQL_USER", "ytdlp"),
        mysql_password=os.environ.get("YTDLP_MYSQL_PASSWORD", ""),
        mysql_database=os.environ.get("YTDLP_MYSQL_DATABASE", "ytdlp_dashboard"),
        allowed_roots=_expand_roots(os.environ.get("YTDLP_ALLOWED_ROOTS")),
        allow_any_output_dir=_get_bool("YTDLP_ALLOW_ANY_OUTPUT_DIR", False),
        parse_timeout=_get_int("YTDLP_PARSE_TIMEOUT", 60, 5, 600),
        max_output_bytes=_get_int("YTDLP_MAX_OUTPUT_BYTES", 8 * 1024 * 1024, 65536, 64 * 1024 * 1024),
        rate_limit=_get_int("YTDLP_RATE_LIMIT", 12, 1, 1000),
        rate_window=_get_int("YTDLP_RATE_WINDOW", 60, 1, 3600),
        min_ytdlp_version=os.environ.get("YTDLP_MIN_VERSION", "2024.01.01"),
        parse_cache_ttl=_get_int("YTDLP_PARSE_CACHE_TTL", 1800, 60, 86400),
        parse_cache_capacity=_get_int("YTDLP_PARSE_CACHE_CAPACITY", 20, 1, 500),
        tools_cache_ttl=_get_int("YTDLP_TOOLS_CACHE_TTL", 300, 10, 86400),
        log_level=_get_level("YTDLP_LOG_LEVEL", "INFO"),
        log_file=(os.environ.get("YTDLP_LOG_FILE") or "").strip(),
        log_max_bytes=_get_int("YTDLP_LOG_MAX_BYTES", 2 * 1024 * 1024, 65536, 64 * 1024 * 1024),
        log_backups=_get_int("YTDLP_LOG_BACKUPS", 3, 1, 20),
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


CONFIG = load_settings()


def ensure_cli_on_path() -> tuple[str, ...]:
    """补齐命令行工具的 PATH。

    从 Dock / Finder 启动的 PyCharm 通常不继承 shell 的 PATH，导致找不到
    Homebrew 安装的 yt-dlp / FFmpeg。只在确实找不到 yt-dlp 时，把常见
    Homebrew bin 目录前置追加到进程 PATH（不覆盖原有值、不改系统设置）。
    """
    if shutil.which("yt-dlp"):
        return ()
    candidates = ("/opt/homebrew/bin", "/usr/local/bin")
    added = tuple(p for p in candidates if os.path.isdir(p))
    if added:
        os.environ["PATH"] = os.pathsep.join([*added, os.environ.get("PATH", "")])
    return added
