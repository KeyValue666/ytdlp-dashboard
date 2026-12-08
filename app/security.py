"""本机服务安全层：CSRF、来源校验、限流、输入校验、错误脱敏。

设计目标：即使本机浏览器打开了恶意第三方页面，也无法借用本服务的
yt-dlp / Cookie 能力。所有外部输入在进入 subprocess 前都被严格约束。
"""

from __future__ import annotations

import hmac
import ipaddress
import re
import secrets
import socket
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .config import CONFIG

# ---------------------------------------------------------------- CSRF
_CSRF_TOKEN = secrets.token_urlsafe(32)


def csrf_token() -> str:
    return _CSRF_TOKEN


def csrf_valid(provided: str | None) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(provided, _CSRF_TOKEN)


# ---------------------------------------------------------------- 限流
class RateLimiter:
    """滑动窗口限流（进程内，单机单用户足够）。"""

    def __init__(self, max_calls: int, window: int) -> None:
        self.max_calls = max_calls
        self.window = window
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, int]:
        """返回 (是否允许, 还需等待的秒数)。"""
        now = time.monotonic()
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.max_calls:
                return False, max(1, int(self.window - (now - bucket[0])) + 1)
            bucket.append(now)
            # 防止字典无限增长
            if len(self._hits) > 256:
                for stale in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window]:
                    self._hits.pop(stale, None)
            return True, 0


PARSE_LIMITER = RateLimiter(CONFIG.rate_limit, CONFIG.rate_window)
WRITE_LIMITER = RateLimiter(max(CONFIG.rate_limit * 3, 30), CONFIG.rate_window)

# 解析并发上限：同一时刻只允许一个 yt-dlp 解析进程，避免拖垮本机
PARSE_SLOT = threading.BoundedSemaphore(1)


class LocalGuardMiddleware(BaseHTTPMiddleware):
    """Host / Origin / Sec-Fetch-Site / CSRF 统一校验。"""

    async def dispatch(self, request: Request, call_next):
        host = (request.headers.get("host") or "").strip().lower()
        if host not in CONFIG.allowed_hosts:
            return JSONResponse(
                {"detail": "请求 Host 不被允许：本服务仅限本机回环地址访问"}, status_code=403
            )

        origin = request.headers.get("origin")
        if origin:
            origin = origin.rstrip("/").lower()
            if origin not in CONFIG.allowed_origins:
                return JSONResponse(
                    {"detail": "跨域来源被拒绝：本服务不接受第三方站点请求"}, status_code=403
                )
        else:
            referer = request.headers.get("referer")
            if referer:
                try:
                    p = urlsplit(referer)
                    referer_origin = f"{p.scheme}://{p.netloc}".lower()
                except ValueError:
                    referer_origin = ""
                if referer_origin not in CONFIG.allowed_origins:
                    return JSONResponse(
                        {"detail": "请求来源被拒绝：本服务不接受第三方站点请求"}, status_code=403
                    )

        # 浏览器主动标记的跨站请求，直接拒绝
        if (request.headers.get("sec-fetch-site") or "").lower() in {"cross-site", "same-site"}:
            return JSONResponse({"detail": "跨站请求被拒绝"}, status_code=403)

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if not csrf_valid(request.headers.get("x-csrf-token")):
                return JSONResponse(
                    {"detail": "CSRF 校验失败：请刷新页面后重试"}, status_code=403
                )

        return await call_next(request)


class ResponseHeadersMiddleware(BaseHTTPMiddleware):
    """统一安全响应头；静态资源禁用浏览器强缓存。

    静态资源不再依赖手工 ``?v=`` 版本号：``no-cache`` 要求每次用 ETag /
    Last-Modified 回源校验，StaticFiles 会正常返回 304，既不失效也不浪费带宽。
    """

    _CSP = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    )

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("Content-Security-Policy", self._CSP)
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.url.path.startswith("/static/"):
            headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


# ---------------------------------------------------------------- 输入校验
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_FORMAT_ID_RE = re.compile(r"^[A-Za-z0-9._+\-]{1,64}$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,127}$")

_URL_MAX_LEN = 2048


class ValidationError(ValueError):
    pass


def validate_url(raw: str) -> str:
    """仅允许普通 http/https 公网 URL；拒绝凭据、控制字符与本机/内网地址。"""
    url = raw.strip()
    if not url or len(url) > _URL_MAX_LEN:
        raise ValidationError("网址为空或过长（上限 2048 字符）")
    if _CONTROL_CHARS.search(url):
        raise ValidationError("网址包含非法控制字符")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValidationError("网址格式无法解析") from exc
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValidationError("仅支持 http / https 网址")
    if not parts.netloc or not parts.hostname:
        raise ValidationError("网址缺少主机名")
    if parts.username or parts.password:
        raise ValidationError("网址中不得包含用户名或密码等凭据信息")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValidationError("网址端口不合法") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValidationError("网址端口不合法")

    host = parts.hostname.strip("[]").lower()
    if host in {"localhost", "localhost.localdomain"}:
        raise ValidationError("不接受指向本机的网址")

    # 注意：ValidationError 继承自 ValueError，不能把它抛在捕获 ValueError 的
    # try 块内，否则会被自己吞掉。这里先解析、再判断。
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        if addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_reserved or addr.is_multicast:
            raise ValidationError("不接受指向本机或内网地址的网址（SSRF 防护）")
        if addr.is_unspecified:
            raise ValidationError("不接受未指定地址")
    elif host.endswith((".local", ".internal", ".localhost")):
        raise ValidationError("不接受指向本机或内网域名的网址")
    return url


def assert_host_is_public(url: str) -> None:
    """解析域名并拒绝指向本机 / 内网的解析结果（防 DNS rebinding 绕过）。

    ``validate_url`` 只能拦住字面 IP；域名指向 127.0.0.1 或 192.168.x.x 时
    必须在这里补一刀。解析失败（离线、域名不存在）不阻断，交给 yt-dlp 报错，
    避免在断网环境下误伤正常输入。
    """
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return
    if not host:
        return
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError, UnicodeError):
        return
    for info in infos:
        raw = str(info[4][0]).split("%", 1)[0]
        try:
            addr = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if (
            addr.is_loopback
            or addr.is_private
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
            or addr.is_unspecified
        ):
            raise ValidationError("该域名解析到本机或内网地址，已拒绝（SSRF 防护）")


def validate_chrome_profile(profile: str | None) -> str:
    value = (profile or "").strip()
    if not value:
        return ""
    if _CONTROL_CHARS.search(value) or not _PROFILE_RE.fullmatch(value):
        raise ValidationError("Chrome profile 名称只允许字母、数字、空格、点、下划线和连字符")
    if ".." in value or ":" in value or "/" in value or "\\" in value:
        raise ValidationError("Chrome profile 名称包含非法字符")
    return value


def validate_format_id(fid: str) -> str:
    value = (fid or "").strip()
    if not _FORMAT_ID_RE.fullmatch(value):
        raise ValidationError("格式 ID 包含非法字符")
    return value


# ---------------------------------------------------------------- 错误脱敏
_URL_RE = re.compile(r"https?://[^\s'\"<>\\)\]}]+", re.IGNORECASE)
_SENSITIVE_LINE_RE = re.compile(
    r"(?im)^\s*(set-cookie|cookie|authorization|proxy-authorization|x-api-key|"
    r"x-auth-token|authentication|x-csrf-token)\s*:.*$"
)
_SENSITIVE_KV_RE = re.compile(
    r"(?i)\b(cookie|authorization|token|signature|sig|session|password|passwd|api[_-]?key)"
    r"\s*[=:]\s*['\"]?[A-Za-z0-9._\-+%/=]{8,}['\"]?"
)
_COOKIE_DB_RE = re.compile(r"(?i)(cookies\.sqlite|cookies-from-browser|cookie database)[^\n]{0,120}")


def _mask_url(match: re.Match[str]) -> str:
    try:
        p = urlsplit(match.group(0))
        host = p.hostname or "(host)"
        port = f":{p.port}" if p.port else ""
        return f"{p.scheme.lower()}://{host}{port}/<路径与参数已隐藏>"
    except ValueError:
        return "<URL 已隐藏>"


def sanitize_text(raw: str | None, max_len: int = 1200) -> str:
    """把 yt-dlp / 网站的原始报错转为可安全展示与记录的摘要。

    隐藏：URL 路径与查询串（常含签名）、Cookie / 认证头、Cookie 数据库细节。
    """
    if not raw:
        return ""
    text = str(raw)
    text = _SENSITIVE_LINE_RE.sub("[敏感请求头已移除]", text)
    text = _SENSITIVE_KV_RE.sub("[敏感字段已移除]", text)
    text = _COOKIE_DB_RE.sub("[Cookie 数据库信息已移除]", text)
    text = _URL_RE.sub(_mask_url, text)
    text = _CONTROL_CHARS.sub(" ", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    if len(text) > max_len:
        text = text[:max_len] + " …（内容过长已截断）"
    return text


def safe_log(message: str) -> str:
    """日志统一入口：只接受已脱敏的短文本，绝不写入完整 stderr / URL。"""
    return sanitize_text(message, 300)
