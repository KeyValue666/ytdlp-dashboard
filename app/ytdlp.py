"""yt-dlp 本机调用层。

硬性约束：
- subprocess 一律使用参数数组 + shell=False，URL 等所有外部输入都是独立 argv 元素。
- 输出大小上限 + 超时 + 进程终止，避免异常站点拖垮本机。
- 返回给前端的字段使用严格白名单：url / http_headers / cookies / fragments /
  manifest / 签名参数等一律不出后端，原始 JSON 不落盘、不写日志。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .config import CONFIG
from .logging import elapsed_ms, get_logger, log_event, mask_argv, mask_url
from .security import (
    ValidationError,
    assert_host_is_public,
    sanitize_text,
    validate_chrome_profile,
    validate_format_id,
    validate_url,
)

_log = get_logger("ytdlp")

YTDLP_BIN = os.environ.get("YTDLP_BIN", "yt-dlp")
FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE_BIN = os.environ.get("FFPROBE_BIN", "ffprobe")

# 允许透传给前端的元数据字段（白名单，绝不包含任何 URL 或凭据）
_META_KEYS = {
    "extractor", "extractor_key", "title", "uploader", "channel", "creator",
    "artist", "id", "duration", "upload_date", "timestamp", "availability",
    "live_status", "playlist", "playlist_id", "playlist_count", "playlist_index",
    "_type", "webpage_url_basename",
}
# 允许透传给前端的格式字段（白名单）
_FORMAT_KEYS = {
    "format_id", "format_note", "ext", "container", "vcodec", "acodec",
    "width", "height", "fps", "tbr", "vbr", "abr", "asr", "audio_channels",
    "dynamic_range", "filesize", "filesize_approx", "protocol", "resolution",
    "language", "video_ext", "audio_ext", "availability", "source_preference",
}

_NONE_CODECS = {"", "none", "null", "n/a", "unknown"}
_AUTH_AVAILABILITY = {"needs_auth", "premium_only", "subscriber_only", "private", "unlisted"}

_AUTH_PATTERNS: list[tuple[str, str, str, bool]] = [
    # (错误码, 正则, 给用户的建议, 是否属于“需要登录”)
    (
        "COOKIE_LOCKED",
        r"(?i)(could not (copy|find) \w+ cookies? database|database is locked|"
        r"chrome.*cookie.*(locked|permission|decrypt|keychain|access)|"
        r"failed to (load|read|decrypt).*cookie|cookies-from-browser.*(error|fail)|"
        r"operation not permitted.*(chrome|cookie))",
        "无法读取浏览器 Cookie。最常见原因是 macOS 未授予「完全磁盘访问权限」："
        "打开 系统设置 → 隐私与安全性 → 完全磁盘访问权限，把启动本服务的终端或 PyCharm 加进去并勾选，"
        "然后完全退出并重开该程序，再重启服务。其次是 Chrome 仍在运行（请完全退出），"
        "或使用了非默认配置文件名（在「Chrome profile」中填写）。"
        "应用不会重试，也不会读取或保存任何 Cookie 内容。",
        False,
    ),
    (
        "AUTH_REQUIRED",
        r"(?i)(sign in to confirm|sign in|log ?in required|login required|members?.?only|"
        r"private video|this video is available to|subscriber|authentication required|"
        r"confirm you.?re not a bot|age.?restricted|content is not available|"
        r"join this channel|需要登录|会员专享)",
        "该视频可能需要登录或会员权限。可勾选「使用本机 Chrome 登录状态」后重新解析；"
        "判断依据是 yt-dlp 的实际报错，而非预设推测。",
        True,
    ),
    (
        "VIDEO_UNAVAILABLE",
        r"(?i)(video unavailable|not available in your country|geo.?restricted|"
        r"has been removed|deleted|account.*terminated)",
        "视频不可用（可能被删除、地区限制或需要登录）。不要反复重试。",
        True,
    ),
    (
        "UNSUPPORTED_URL",
        r"(?i)(unsupported url|no video formats|not a valid url|extractor.*not found|"
        r"no suitable extractor|url could not be)",
        "该网址未解析出可用格式：可能站点不受支持、链接失效，或需要先登录。",
        False,
    ),
    (
        "OLD_VERSION",
        r"(?i)(update yt-dlp|yt-dlp is out of date|version.*outdated|unable to extract)",
        "本机 yt-dlp 版本可能过旧，建议执行：brew upgrade yt-dlp（或 pip install -U yt-dlp）。",
        False,
    ),
    (
        "NETWORK_ERROR",
        r"(?i)(unable to download webpage|connection (refused|reset|timed out)|"
        r"temporary failure|name resolution|ssl:|network is unreachable|http error 5\d\d|"
        r"timed out|read operation timed out)",
        "网络访问失败：请检查网络或代理设置后重试。",
        False,
    ),
]


class ParseError(RuntimeError):
    def __init__(
        self, code: str, message: str, hint: str = "", auth_required: bool = False, detail: str = ""
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.auth_required = auth_required
        self.detail = detail

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": sanitize_text(self.message),
            "hint": sanitize_text(self.hint),
            "auth_required": self.auth_required,
            "detail": sanitize_text(self.detail, 600),
        }


# 对外展示的错误摘要：固定由后端生成，不透传站点原文。
_SUMMARY_BY_CODE = {
    "COOKIE_LOCKED": "无法读取本机 Chrome Cookie",
    "AUTH_REQUIRED": "该视频需要登录或会员权限",
    "VIDEO_UNAVAILABLE": "视频当前不可用",
    "UNSUPPORTED_URL": "该网址未解析出可用格式",
    "OLD_VERSION": "本机 yt-dlp 版本可能过旧",
    "NETWORK_ERROR": "网络访问失败",
    "PARSE_FAILED": "yt-dlp 未能返回可用元数据",
}

# yt-dlp 非零退出码的有限映射；未知退出码只作附加提示，不猜测原因。
_EXIT_HINTS = {
    2: "yt-dlp 参数解析失败（可能是版本差异导致参数不兼容），建议先升级 yt-dlp。",
}


@dataclass
class CaptureResult:
    stdout: bytes
    stderr: bytes
    returncode: int
    timed_out: bool = False
    overflow: bool = False


def _resolve_bin(name: str) -> str:
    if os.path.isabs(name) or os.sep in name:
        return name
    found = shutil.which(name)
    return found or name


def _run_capture(argv: list[str], timeout: int, max_bytes: int) -> CaptureResult:
    """安全地运行外部命令：参数数组、shell=False、超时、输出大小上限。"""
    bin_path = _resolve_bin(argv[0])
    if not shutil.which(bin_path) and not Path(bin_path).is_file():
        log_event(_log, logging.WARNING, "exec.missing", bin=argv[0], resolved=bin_path)
        raise ParseError("TOOL_MISSING", f"未找到命令：{argv[0]}", "请确认已安装并加入 PATH。")
    full_argv = [bin_path, *argv[1:]]
    started = time.perf_counter()
    # argv 进日志前必须脱敏：URL 只留主机，避免把签名参数写进终端或文件。
    log_event(
        _log, logging.DEBUG, "exec.start",
        bin=bin_path, argv=mask_argv(full_argv), timeout=timeout, max_bytes=max_bytes,
    )
    try:
        proc = subprocess.Popen(
            full_argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
    except (OSError, ValueError) as exc:
        log_event(_log, logging.ERROR, "exec.spawn_failed", bin=bin_path, error=type(exc).__name__)
        raise ParseError("TOOL_MISSING", f"无法启动命令 {argv[0]}：{exc}", "请检查本机安装。") from None
    log_event(_log, logging.DEBUG, "exec.spawned", pid=proc.pid, bin=bin_path)

    out_buf = bytearray()
    err_buf = bytearray()
    state = {"total": 0, "overflow": False}

    def pump(fd: int, sink: bytearray) -> None:
        while True:
            try:
                chunk = os.read(fd, 8192)
            except OSError:
                break
            if not chunk:
                break
            state["total"] += len(chunk)
            if state["total"] > max_bytes:
                state["overflow"] = True
                try:
                    proc.kill()
                except OSError:
                    pass
                break
            sink.extend(chunk)

    assert proc.stdout is not None and proc.stderr is not None
    threads = [
        threading.Thread(target=pump, args=(proc.stdout.fileno(), out_buf), daemon=True),
        threading.Thread(target=pump, args=(proc.stderr.fileno(), err_buf), daemon=True),
    ]
    for t in threads:
        t.start()

    timed_out = False
    try:
        returncode = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            proc.kill()
        except OSError:
            pass
        returncode = proc.wait(timeout=5)
    for t in threads:
        t.join(timeout=3)
    try:
        proc.stdout.close()
        proc.stderr.close()
    except OSError:
        pass
    log_event(
        _log,
        logging.WARNING if (timed_out or state["overflow"] or returncode != 0) else logging.INFO,
        "exec.end",
        bin=Path(bin_path).name, rc=returncode,
        timed_out=timed_out or None, overflow=state["overflow"] or None,
        stdout_bytes=len(out_buf), stderr_bytes=len(err_buf),
        ms=elapsed_ms(started),
    )
    return CaptureResult(
        stdout=bytes(out_buf),
        stderr=bytes(err_buf),
        returncode=returncode,
        timed_out=timed_out,
        overflow=state["overflow"],
    )


# ---------------------------------------------------------------- 工具检查
def _version_tuple(raw: str) -> tuple[int, int, int]:
    match = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", raw)
    return tuple(int(x) for x in match.groups()) if match else (0, 0, 0)  # type: ignore[return-value]


def probe_tools() -> dict[str, Any]:
    """检查 yt-dlp / FFmpeg / FFprobe 是否可用及版本。"""
    result: dict[str, Any] = {}
    for key, binary, args in (
        ("ytdlp", YTDLP_BIN, ["--version"]),
        ("ffmpeg", FFMPEG_BIN, ["-version"]),
        ("ffprobe", FFPROBE_BIN, ["-version"]),
    ):
        try:
            cap = _run_capture([binary, *args], timeout=10, max_bytes=64 * 1024)
            text = cap.stdout.decode("utf-8", "replace").strip().splitlines()
            version = text[0].strip() if text else ""
            ok = cap.returncode == 0 and bool(version)
            item: dict[str, Any] = {"ok": ok, "version": version[:160]}
            if key == "ytdlp" and ok:
                current = _version_tuple(version)
                minimum = _version_tuple(CONFIG.min_ytdlp_version)
                item["version_number"] = version.strip()
                item["min_version"] = CONFIG.min_ytdlp_version
                item["version_ok"] = current >= minimum
                if not item["version_ok"]:
                    item["warning"] = f"yt-dlp 版本低于建议的 {CONFIG.min_ytdlp_version}，部分站点可能解析失败"
            result[key] = item
        except ParseError as exc:
            log_event(_log, logging.WARNING, "tools.probe_failed", tool=key, code=exc.code, error=exc.message)
            result[key] = {"ok": False, "version": "", "error": exc.message}
    return result


# ---------------------------------------------------------------- 错误分类
def _classify_failure(cap: CaptureResult, timeout: int) -> ParseError:
    """归类失败原因并记一条日志（只记错误码与长度，不记 stderr 原文）。"""
    error = _classify_failure_impl(cap, timeout)
    log_event(
        _log,
        logging.WARNING,
        "parse.classified",
        code=error.code,
        auth=error.auth_required or None,
        rc=cap.returncode,
        timed_out=cap.timed_out or None,
        overflow=cap.overflow or None,
        stderr_len=len(cap.stderr),
        detail_len=len(error.detail or "") or None,
    )
    return error


def _classify_failure_impl(cap: CaptureResult, timeout: int) -> ParseError:
    """把失败归类为稳定错误码 + 后端摘要。

    展示层只使用 ``message`` / ``hint``；``detail`` 是脱敏后的原文摘要，
    仅用于折叠展示与排障，绝不进入日志或落盘。
    """
    stderr = cap.stderr.decode("utf-8", "replace")
    detail = sanitize_text(stderr, 600)
    if cap.timed_out:
        return ParseError(
            "TIMEOUT",
            f"解析超时（超过 {timeout} 秒）",
            "网络可能较慢或站点响应异常；可稍后重试，或在设置中调大 YTDLP_PARSE_TIMEOUT。",
            detail=detail,
        )
    if cap.overflow:
        return ParseError(
            "OUTPUT_TOO_LARGE",
            "yt-dlp 输出超过大小上限，已终止进程",
            "该页面元数据异常庞大（可能是播放列表或异常响应）；已强制单视频解析，请更换链接。",
            detail=detail,
        )
    for code, pattern, hint, auth in _AUTH_PATTERNS:
        if re.search(pattern, stderr):
            return ParseError(
                code,
                _SUMMARY_BY_CODE.get(code, code),
                hint,
                auth,
                detail=detail,
            )
    fallback_hint = "请确认网址有效、站点受支持，且 yt-dlp 为较新版本。完整错误详情已做脱敏处理。"
    exit_hint = _EXIT_HINTS.get(cap.returncode)
    if exit_hint:
        fallback_hint = f"{exit_hint} {fallback_hint}"
    if not detail:
        detail = sanitize_text(cap.stdout[:500].decode("utf-8", "replace"), 600)
    return ParseError(
        "PARSE_FAILED",
        _SUMMARY_BY_CODE["PARSE_FAILED"],
        fallback_hint,
        detail=detail,
    )


# ---------------------------------------------------------------- 格式规范化
def _has_codec(value: Any) -> bool:
    return bool(value) and str(value).strip().lower() not in _NONE_CODECS


def _num(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _size_info(fmt: dict[str, Any]) -> dict[str, Any]:
    exact = _num(fmt.get("filesize"))
    approx = _num(fmt.get("filesize_approx"))
    if exact and exact > 0:
        return {"size_bytes": int(exact), "size_kind": "exact", "size_label": "精确"}
    if approx and approx > 0:
        return {"size_bytes": int(approx), "size_kind": "approx", "size_label": "估算"}
    return {"size_bytes": None, "size_kind": "unknown", "size_label": "未知"}


def _is_storyboard(fmt: dict[str, Any]) -> bool:
    note = str(fmt.get("format_note") or "").lower()
    fid = str(fmt.get("format_id") or "").lower()
    ext = str(fmt.get("ext") or "").lower()
    protocol = str(fmt.get("protocol") or "").lower()
    return (
        "storyboard" in note
        or "storyboard" in fid
        or protocol in {"mhtml", "image"}
        or ext in {"mhtml", "jpg", "jpeg", "png", "webp"}
        or fid.startswith("sb")
    )


def _normalize_format(fmt: dict[str, Any], availability: str) -> dict[str, Any] | None:
    fid = str(fmt.get("format_id") or "").strip()
    if not fid or _is_storyboard(fmt):
        return None
    has_video = _has_codec(fmt.get("vcodec"))
    has_audio = _has_codec(fmt.get("acodec"))
    if not has_video and not has_audio:
        return None
    kind = "muxed" if has_video and has_audio else ("video" if has_video else "audio")

    safe = {k: fmt.get(k) for k in _FORMAT_KEYS if k in fmt}
    item: dict[str, Any] = {
        "format_id": fid,
        "kind": kind,
        "ext": str(fmt.get("ext") or "unknown"),
        "container": str(fmt.get("container") or fmt.get("ext") or "unknown"),
        "vcodec": str(fmt.get("vcodec") or "none"),
        "acodec": str(fmt.get("acodec") or "none"),
        "width": fmt.get("width"),
        "height": fmt.get("height"),
        "fps": _num(fmt.get("fps")),
        "tbr": _num(fmt.get("tbr")),
        "vbr": _num(fmt.get("vbr")),
        "abr": _num(fmt.get("abr")),
        "asr": _num(fmt.get("asr")),
        "audio_channels": _num(fmt.get("audio_channels")),
        "format_note": str(fmt.get("format_note") or "")[:120],
        "protocol": str(fmt.get("protocol") or "")[:40],
        "language": str(fmt.get("language") or "")[:40],
    }
    item.update(_size_info(fmt))

    dr = str(fmt.get("dynamic_range") or "").strip()
    hdr = ""
    if dr and dr.lower() not in {"sdr", "none", "unknown"}:
        hdr = dr
    elif re.search(r"(?i)\b(hdr|hlg|dolby vision|\bdv\b|hdr10)", f"{item['format_note']} {item['vcodec']}"):
        hdr = "HDR（依据格式备注/编码字段）"
    item["hdr"] = hdr

    fmt_availability = str(fmt.get("availability") or "").strip().lower()
    effective = fmt_availability or availability
    item["needs_auth"] = effective in _AUTH_AVAILABILITY
    item["auth_note"] = (
        "需要登录 / 可能需要会员（依据 yt-dlp 的 availability 字段）"
        if item["needs_auth"]
        else ""
    )
    # safe 里保留 yt-dlp 原始数值字段（已白名单过滤），供前端展示更细信息
    item["extra"] = {k: v for k, v in safe.items() if k not in item and isinstance(v, (int, float, str, type(None)))}
    return item


def _sort_key(item: dict[str, Any]) -> tuple[float, ...]:
    if item["kind"] == "audio":
        return (
            item.get("abr") or item.get("tbr") or 0,
            item.get("asr") or 0,
            item.get("size_bytes") or 0,
        )
    return (
        item.get("height") or 0,
        item.get("tbr") or item.get("vbr") or 0,
        item.get("fps") or 0,
        item.get("size_bytes") or 0,
    )


def _safe_meta(info: dict[str, Any], url: str) -> dict[str, Any]:
    raw = {k: info.get(k) for k in _META_KEYS if k in info}
    try:
        domain = urlsplit(url).hostname or ""
    except ValueError:
        domain = ""
    upload_date = str(raw.get("upload_date") or "")
    if re.fullmatch(r"\d{8}", upload_date):
        upload_date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"
    duration = _num(raw.get("duration"))
    availability = str(raw.get("availability") or "").strip().lower()
    is_playlist = (
        str(raw.get("_type") or "").lower() == "playlist"
        or raw.get("playlist_count") is not None
        or raw.get("playlist") is not None
        or raw.get("playlist_id") is not None
    )
    return {
        "source": str(raw.get("extractor_key") or raw.get("extractor") or domain or "未知"),
        "domain": domain,
        "title": str(raw.get("title") or "（无标题）"),
        "uploader": str(raw.get("uploader") or raw.get("channel") or raw.get("creator") or raw.get("artist") or "未知"),
        "video_id": str(raw.get("id") or "未知"),
        "duration": int(duration) if duration else None,
        "upload_date": upload_date or "未知",
        "is_playlist": bool(is_playlist),
        "availability": availability or "public",
        "live_status": str(raw.get("live_status") or ""),
    }


def _parse_json(stdout: bytes) -> dict[str, Any] | None:
    text = stdout.decode("utf-8", "replace").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # 容错：从后往前找最后一个可解析的 JSON 对象行
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _cookie_args(use_cookies: bool, profile: str) -> list[str]:
    if not use_cookies:
        return []
    value = f"chrome:{profile}" if profile else "chrome"
    return ["--cookies-from-browser", value]


def build_parse_argv(url: str, use_cookies: bool, profile: str) -> list[str]:
    """构造解析参数数组（不执行、不拼接 shell 字符串）。"""
    return [
        YTDLP_BIN,
        "--dump-single-json",
        "--skip-download",
        "--no-playlist",
        "--no-cache-dir",
        *_cookie_args(use_cookies, profile),
        url,
    ]


def do_parse(url: str, use_cookies: bool, chrome_profile: str) -> dict[str, Any]:
    """执行一次解析并返回严格白名单化的数据。"""
    started = time.perf_counter()
    url = validate_url(url)
    assert_host_is_public(url)
    profile = validate_chrome_profile(chrome_profile)
    argv = build_parse_argv(url, use_cookies, profile)
    log_event(
        _log, logging.INFO, "parse.validated",
        url=mask_url(url), cookies=use_cookies, profile=profile or None,
    )
    cap = _run_capture(argv, CONFIG.parse_timeout, CONFIG.max_output_bytes)
    if cap.returncode != 0 or cap.timed_out or cap.overflow:
        raise _classify_failure(cap, CONFIG.parse_timeout)
    info = _parse_json(cap.stdout)
    if info is None:
        log_event(
            _log, logging.WARNING, "parse.bad_json",
            rc=cap.returncode, stdout_bytes=len(cap.stdout), stderr_bytes=len(cap.stderr),
        )
        raise ParseError(
            "BAD_JSON",
            "yt-dlp 返回的元数据不是有效 JSON",
            "请确认 yt-dlp 版本较新，且链接指向单个视频。",
        )
    log_event(
        _log, logging.DEBUG, "parse.json_ok",
        keys=len(info), out_bytes=len(cap.stdout), ms=elapsed_ms(started),
    )

    availability = str(info.get("availability") or "").strip().lower()
    raw_formats = info.get("formats")
    if not isinstance(raw_formats, list):
        raw_formats = []
    normalized: list[dict[str, Any]] = []
    for fmt in raw_formats:
        if not isinstance(fmt, dict):
            continue
        try:
            validate_format_id(str(fmt.get("format_id") or ""))
            item = _normalize_format(fmt, availability)
        except ValidationError:
            continue
        if item:
            normalized.append(item)
    normalized.sort(key=_sort_key, reverse=True)

    meta = _safe_meta(info, url)
    groups: dict[str, list[dict[str, Any]]] = {"audio": [], "video": [], "muxed": []}
    for item in normalized:
        groups[item["kind"]].append(item)
    for items in groups.values():
        for idx, item in enumerate(items):
            item["best"] = idx == 0

    log_event(
        _log, logging.INFO, "parse.formats",
        raw=len(raw_formats), kept=len(normalized),
        audio=len(groups["audio"]), video=len(groups["video"]), muxed=len(groups["muxed"]),
        playlist=meta["is_playlist"], source=meta["source"],
        availability=meta["availability"], ms=elapsed_ms(started),
    )

    auth_required = availability in _AUTH_AVAILABILITY
    auth_source = "yt-dlp 元数据的 availability 字段" if auth_required else ""
    auth_hint = (
        "该视频元数据标记为受限（可能需要登录或会员）。判断依据来自 yt-dlp 的实际格式结果。"
        if auth_required
        else ""
    )
    failure_detail = ""
    if not normalized and cap.stderr:
        # 有报错但未返回格式：按错误模式给出更具体的提示
        failure = _classify_failure(cap, CONFIG.parse_timeout)
        failure_detail = failure.detail
        if failure.code in {"AUTH_REQUIRED", "VIDEO_UNAVAILABLE"}:
            auth_required = True
            auth_source = "yt-dlp 的实际错误信息"
            auth_hint = failure.hint

    if not normalized:
        raise ParseError(
            "NO_FORMATS",
            "未解析到任何可用格式",
            (auth_hint or "该链接可能不受支持、需要登录，或站点返回异常。") + " 可勾选 Chrome Cookie 后重试。",
            auth_required,
            detail=failure_detail,
        )

    entry = PARSE_CACHE.put(url, groups)
    return {
        "parse_id": entry.parse_id,
        "video": meta,
        "formats": groups,
        "counts": {k: len(v) for k, v in groups.items()},
        "auth": {
            "required": auth_required,
            "source": auth_source,
            "hint": auth_hint,
            "cookies_used": use_cookies,
        },
        # 用于生成默认文件名，不含任何 URL
        "suggested_names": _suggest_title(meta["title"]),
    }


def _suggest_title(title: str) -> str:
    """延后导入避免循环依赖；只做清理，不编造。"""
    from .files import clean_filename, guess_song_title

    guess = guess_song_title(title)
    return {"title": clean_filename(title), **guess}


# ---------------------------------------------------------------- 内存缓存
@dataclass
class CacheEntry:
    parse_id: str
    url: str
    formats: dict[str, dict[str, dict[str, Any]]]
    created: float = field(default_factory=time.monotonic)

    def find(self, fid: str) -> dict[str, Any] | None:
        for group in self.formats.values():
            if fid in group:
                return group[fid]
        return None


class ParseCache:
    """进程内、带 TTL 与容量上限的轻量缓存。

    只保存已校验的 URL 与白名单化格式摘要；不保存原始 JSON、不落盘、不写日志。
    进程重启即失效（符合「不持久化解析结果」的要求）。
    """

    def __init__(self, ttl: int = 1800, capacity: int = 20) -> None:
        self.ttl = ttl
        self.capacity = capacity
        self._data: dict[str, CacheEntry] = {}
        self._lock = threading.Lock()

    def put(self, url: str, groups: dict[str, list[dict[str, Any]]]) -> CacheEntry:
        index = {
            kind: {item["format_id"]: item for item in items}
            for kind, items in groups.items()
        }
        import secrets

        with self._lock:
            now = time.monotonic()
            expired = [k for k, v in self._data.items() if now - v.created > self.ttl]
            for key in expired:
                self._data.pop(key, None)
            evicted: list[str] = []
            while len(self._data) >= self.capacity:
                oldest = min(self._data.items(), key=lambda kv: kv[1].created)[0]
                self._data.pop(oldest, None)
                evicted.append(oldest)
            entry = CacheEntry(parse_id=secrets.token_urlsafe(16), url=url, formats=index, created=now)
            self._data[entry.parse_id] = entry
            log_event(
                _log, logging.DEBUG, "cache.put",
                parse_id=entry.parse_id[:8], size=len(self._data),
                expired=len(expired) or None, evicted=len(evicted) or None,
            )
            return entry

    def get(self, parse_id: str) -> CacheEntry | None:
        with self._lock:
            entry = self._data.get(parse_id)
            if entry is None:
                log_event(_log, logging.DEBUG, "cache.miss", parse_id=(parse_id or "")[:8], size=len(self._data))
                return None
            age = time.monotonic() - entry.created
            if age > self.ttl:
                self._data.pop(parse_id, None)
                log_event(_log, logging.INFO, "cache.expired", parse_id=parse_id[:8], age_s=round(age, 1), ttl=self.ttl)
                return None
            log_event(_log, logging.DEBUG, "cache.hit", parse_id=parse_id[:8], age_s=round(age, 1))
            return entry


PARSE_CACHE = ParseCache(CONFIG.parse_cache_ttl, CONFIG.parse_cache_capacity)
