"""本机运行日志。

约束（与项目的安全模型保持一致）：
- 只写本机 stderr；可选写本地文件，默认不落盘。
- 进入日志的文本一律脱敏：URL 只保留 ``scheme://host``，隐藏路径与查询串（常含签名）；
  CSRF、Cookie、授权头、密码只记录「存在与否 / 长度」，绝不记录值。
- 原始 yt-dlp stderr 永不写日志，只写错误码、长度与已脱敏摘要。
- 默认 INFO 覆盖所有关键节点；``YTDLP_LOG_LEVEL=DEBUG`` 追加 argv、格式明细、
  缓存淘汰等高频细节。
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import sys
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

LOGGER_NAME = "ytdlp"

_URL_RE = re.compile(r"https?://[^\s'\"<>]+(?:<[^>]*>)?", re.IGNORECASE)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(token|csrf|secret|password|passwd|cookie|authorization|api[_-]?key|credential)"
)
_SENSITIVE_VALUE_RE = re.compile(
    r"(?i)\b(token|csrf|secret|password|passwd|cookie|authorization|api[_-]?key|credential)"
    r"\s*[=:]\s*[^\s,;]+"
)

_request_id: ContextVar[str] = ContextVar("ytdlp_request_id", default="")
_configured = False


# ---------------------------------------------------------------- 请求上下文
def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def bind_request_id(value: str | None = None):
    """绑定请求 ID，返回用于 reset 的 token。"""
    return _request_id.set(value or new_request_id())


def reset_request_id(token) -> None:
    try:
        _request_id.reset(token)
    except (ValueError, LookupError):  # pragma: no cover - 跨线程残留时忽略
        pass


def current_request_id() -> str:
    return _request_id.get()


# ---------------------------------------------------------------- 脱敏
def mask_url(url: str) -> str:
    """把 URL 压缩成 ``scheme://host[:port]/<隐藏>``。"""
    text = str(url or "")
    try:
        parts = urlsplit(text)
    except ValueError:
        return "<URL 无法解析>"
    if not parts.scheme or not parts.hostname:
        return f"<非 URL，{len(text)} 字符>"
    # 幂等：已经脱敏过的形式直接返回，避免二次处理出现「隐藏的隐藏」。
    if parts.path.startswith("/<") and parts.path.endswith(">"):
        return text
    port = f":{parts.port}" if parts.port else ""
    has_query = "?" in text
    origin = f"{parts.scheme.lower()}://{parts.hostname}{port}"
    # 只有协议 + 主机、没有路径与查询串时无需遮蔽（例如本机服务地址）。
    if not has_query and parts.path in {"", "/"}:
        return origin
    suffix = "路径与查询串已隐藏" + ("，含query" if has_query else "")
    return f"{origin}/<{suffix}>"


def mask_text(text: str, limit: int = 600) -> str:
    """通用文本脱敏：先压缩 URL（顺带带走其中的签名参数），再抹敏感键值，最后截断。"""
    value = str(text or "")
    value = _URL_RE.sub(lambda m: mask_url(m.group(0)), value)
    value = _SENSITIVE_VALUE_RE.sub(r"\1=<redacted>", value)
    if len(value) > limit:
        value = value[:limit] + "…（已截断）"
    return value


def mask_argv(argv: list[str]) -> str:
    """命令行脱敏：URL 只留主机，敏感键丢弃，其余原样（便于排障）。"""
    parts: list[str] = []
    for item in argv:
        text = str(item)
        if _URL_RE.fullmatch(text):
            parts.append(mask_url(text))
        elif _SENSITIVE_KEY_RE.fullmatch(text.split("=", 1)[0].lstrip("-")):
            parts.append("<redacted>")
        else:
            parts.append(text if " " not in text else f'"{text}"')
    return " ".join(parts)


def kv(**fields: Any) -> str:
    """把结构化字段拼成 ``key=value key=value``；敏感键的字符串值只留长度。

    布尔 / 数字不受影响：``cookies=False`` 这类信息本身不含密，遮蔽反而误导。
    """
    items: list[str] = []
    for key, value in fields.items():
        if value is None:
            continue
        if _SENSITIVE_KEY_RE.search(key) and not isinstance(value, (bool, int, float)):
            items.append(f"{key}=<hidden len={len(str(value))}>")
            continue
        text = str(value)
        if text == "" or any(ch.isspace() for ch in text):
            items.append(f'{key}="{text}"')
        else:
            items.append(f"{key}={text}")
    return " ".join(items)


def elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


# ---------------------------------------------------------------- 过滤器与格式
class RedactFilter(logging.Filter):
    """最后一道防线：任何 handler 输出前再脱敏一次。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - 格式化失败不应阻断日志
            return True
        cleaned = mask_text(message, limit=4000)
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        return True


class Formatter(logging.Formatter):
    """``HH:MM:SS.mmm LEVEL [请求ID] 模块 事件 字段=值``。"""

    def format(self, record: logging.LogRecord) -> str:
        rid = getattr(record, "request_id", "") or _request_id.get() or "-"
        record.rid = rid[:12]
        return super().format(record)


def build_formatter() -> Formatter:
    return Formatter(
        fmt="%(asctime)s.%(msecs)03d %(levelname)-5s [%(rid)s] %(name)s %(message)s",
        datefmt="%H:%M:%S",
    )


# ---------------------------------------------------------------- 装配
def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.{name}")


def log_event(logger: logging.Logger, level: int, event: str, **fields: Any) -> None:
    """统一的「事件 + 结构化字段」写法；级别未开启时零成本。"""
    if not logger.isEnabledFor(level):
        return
    detail = kv(**fields)
    logger.log(level, "%s%s", event, (" " + detail) if detail else "")


def log_exception(
    logger: logging.Logger, event: str, exc: BaseException, **fields: Any
) -> None:
    if not logger.isEnabledFor(logging.ERROR):
        return
    logger.error(
        "%s %s",
        event,
        kv(exc=type(exc).__name__, **fields),
        exc_info=(type(exc), exc, exc.__traceback__),
    )


def setup_logging(force: bool = False) -> None:
    """装配日志。可重复调用，不会叠加 handler。"""
    global _configured
    if _configured and not force:
        return

    # 延迟导入避免与 config 形成循环依赖（config 不导入本模块）。
    from .config import CONFIG

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(CONFIG.log_level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # pragma: no cover
            pass

    formatter = build_formatter()
    redactor = RedactFilter()

    stream = logging.StreamHandler(stream=sys.stderr)
    stream.setFormatter(formatter)
    stream.addFilter(redactor)
    logger.addHandler(stream)

    if CONFIG.log_file:
        path = Path(CONFIG.log_file).expanduser()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                str(path),
                maxBytes=CONFIG.log_max_bytes,
                backupCount=CONFIG.log_backups,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.addFilter(redactor)
            logger.addHandler(file_handler)
        except OSError as exc:
            logger.warning("log.file_disabled %s", kv(path=str(path), error=exc.strerror))

    # uvicorn 自带的访问日志会把原始 path / query 写出来，统一交给我们的中间件。
    for noisy in ("uvicorn.access", "uvicorn.error", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _configured = True
