"""本机 API 路由。

所有新增接口仅服务于 127.0.0.1 上的页面；写操作由安全中间件统一做
Host / Origin / Sec-Fetch-Site / CSRF 校验，此处再做限流与业务校验。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import __version__
from .command import CommandError, build_command
from .config import CONFIG
from .db import (
    KEY_ALLOWED_ROOTS,
    KEY_AUDIO_DIR,
    KEY_CHROME_PROFILE,
    KEY_COOKIES_DEFAULT,
    KEY_FILENAME_RULE,
    KEY_VIDEO_DIR,
    StoreError,
)
from .files import (
    DirError,
    browse_dir,
    check_output_dir,
    create_subdir,
    resolve_allowed_roots,
    validate_root_candidate,
)
from .models import CheckDirRequest, CommandRequest, ParseRequest, SettingsPayload
from .security import (
    PARSE_LIMITER,
    PARSE_SLOT,
    WRITE_LIMITER,
    ValidationError,
    csrf_token,
    sanitize_text,
    validate_chrome_profile,
)
from .state import STORE
from .ytdlp import PARSE_CACHE, ParseError, do_parse, probe_tools

router = APIRouter(prefix="/api")

_TOOLS_CACHE: dict[str, Any] = {"data": None, "at": 0.0}
_TOOLS_TTL = CONFIG.tools_cache_ttl


class CreateDirRequest(BaseModel):
    parent: str = Field(min_length=1, max_length=4096)
    name: str = Field(min_length=1, max_length=80)


def _fail(status: int, code: str, message: str, hint: str = "", **extra: Any) -> None:
    # detail 可能来自外部 stderr，统一再脱敏一次（幂等）
    if isinstance(extra.get("detail"), str):
        extra["detail"] = sanitize_text(extra["detail"], 600)
    raise HTTPException(
        status_code=status,
        detail={
            "code": code,
            "message": sanitize_text(message),
            "hint": sanitize_text(hint),
            **extra,
        },
    )


def _current_roots() -> tuple[Path, ...]:
    settings = STORE.get_all()
    return resolve_allowed_roots(settings.get(KEY_ALLOWED_ROOTS))


def _check_write_limit() -> None:
    ok, wait = WRITE_LIMITER.check("write")
    if not ok:
        _fail(429, "RATE_LIMIT", "操作过于频繁", f"请约 {wait} 秒后再试。")


@router.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "version": __version__, "host": CONFIG.host, "port": CONFIG.port}


@router.get("/bootstrap")
def bootstrap() -> dict[str, Any]:
    """页面初始化数据：CSRF token、工具版本、已保存设置、安全边界说明。"""
    tools = _get_tools()
    settings = STORE.get_all()
    roots = resolve_allowed_roots(settings.get(KEY_ALLOWED_ROOTS))
    return {
        "csrf_token": csrf_token(),
        "app_version": __version__,
        "schema_version": STORE.schema_version,
        "tools": tools,
        "settings": settings,
        "allowed_roots": [str(r) for r in roots],
        "default_audio_dir": CONFIG.default_audio_dir,
        "default_video_dir": CONFIG.default_video_dir,
        "limits": {
            "parse_timeout": CONFIG.parse_timeout,
            "max_output_bytes": CONFIG.max_output_bytes,
            "rate_limit": CONFIG.rate_limit,
            "rate_window": CONFIG.rate_window,
            "allow_any_output_dir": CONFIG.allow_any_output_dir,
        },
        "security_notes": [
            "本服务只监听 127.0.0.1，不接受公网与第三方站点请求。",
            "浏览器出于安全限制不会暴露本机真实路径；目录通过本机服务端在允许根路径内浏览或手动输入绝对路径。",
            "Cookie 仅由本机 yt-dlp 从本机 Chrome 读取，应用不读取、不保存、不显示 Cookie 内容。",
            "应用只解析元数据并生成命令，绝不在后台执行下载。",
        ],
    }


def _get_tools(refresh: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    if not refresh and _TOOLS_CACHE["data"] and now - _TOOLS_CACHE["at"] < _TOOLS_TTL:
        return _TOOLS_CACHE["data"]
    data = probe_tools()
    _TOOLS_CACHE["data"] = data
    _TOOLS_CACHE["at"] = now
    return data


@router.get("/tools")
def tools(refresh: bool = Query(default=False)) -> dict[str, Any]:
    return _get_tools(refresh)


@router.post("/parse")
def parse(payload: ParseRequest) -> dict[str, Any]:
    ok, wait = PARSE_LIMITER.check("parse")
    if not ok:
        _fail(429, "RATE_LIMIT", "解析请求过于频繁", f"请约 {wait} 秒后再试，避免对站点与本机造成压力。")
    if not PARSE_SLOT.acquire(blocking=False):
        _fail(429, "PARSE_BUSY", "已有一个解析任务正在进行", "请等待当前解析结束后再试；应用限制同时只运行一个 yt-dlp 进程。")
    try:
        try:
            return do_parse(payload.url, payload.use_cookies, payload.chrome_profile)
        except ValidationError as exc:
            _fail(400, "INVALID_INPUT", str(exc))
        except ParseError as exc:
            _fail(400, exc.code, exc.message, exc.hint, auth_required=exc.auth_required, detail=exc.detail)
    finally:
        PARSE_SLOT.release()


@router.post("/settings")
def save_settings(payload: SettingsPayload) -> dict[str, Any]:
    _check_write_limit()
    values: dict[str, str] = {}
    roots = _current_roots()

    for key, raw in ((KEY_AUDIO_DIR, payload.audio_dir), (KEY_VIDEO_DIR, payload.video_dir)):
        if raw is not None:
            checked = check_output_dir(raw, roots, CONFIG.allow_any_output_dir)
            if not checked["ok"]:
                _fail(400, "DIR_INVALID", f"输出目录无效：{checked['reason']}", "请选择一个已存在、可写且位于允许根路径内的文件夹。")
            values[key] = checked["path"]

    if payload.filename_rule is not None:
        values[KEY_FILENAME_RULE] = payload.filename_rule
    if payload.cookies_default is not None:
        values[KEY_COOKIES_DEFAULT] = "1" if payload.cookies_default else "0"
    if payload.chrome_profile is not None:
        try:
            values[KEY_CHROME_PROFILE] = validate_chrome_profile(payload.chrome_profile)
        except ValidationError as exc:
            _fail(400, "INVALID_INPUT", str(exc))
    if payload.allowed_roots is not None:
        resolved: list[str] = []
        for item in payload.allowed_roots:
            try:
                path = validate_root_candidate(str(item))
            except DirError as exc:
                _fail(400, "DIR_INVALID", f"允许根目录无效：{exc}")
            if str(path) not in resolved:
                resolved.append(str(path))
        values[KEY_ALLOWED_ROOTS] = os.pathsep.join(resolved)  # 空串 = 使用服务端默认根

    try:
        settings = STORE.update(values)
    except StoreError as exc:
        _fail(500, "DB_ERROR", str(exc))
    return {
        "settings": settings,
        "allowed_roots": [str(r) for r in resolve_allowed_roots(settings.get(KEY_ALLOWED_ROOTS))],
    }


@router.post("/check-dir")
def check_dir(payload: CheckDirRequest) -> dict[str, Any]:
    _check_write_limit()
    roots = _current_roots()
    result = check_output_dir(payload.path, roots, CONFIG.allow_any_output_dir)
    return {**result, "roots": [str(r) for r in roots]}


@router.post("/dirs")
def list_dirs(payload: CheckDirRequest) -> dict[str, Any]:
    _check_write_limit()
    try:
        return browse_dir(payload.path, _current_roots())
    except DirError as exc:
        _fail(400, "DIR_INVALID", str(exc))


@router.post("/dirs/create")
def create_dir(payload: CreateDirRequest) -> dict[str, Any]:
    _check_write_limit()
    try:
        return create_subdir(payload.parent, payload.name, _current_roots())
    except DirError as exc:
        _fail(400, "DIR_INVALID", str(exc))
    except OSError:
        _fail(400, "DIR_INVALID", "创建文件夹失败（权限不足或路径已存在）")


@router.post("/command")
def generate_command(payload: CommandRequest) -> dict[str, Any]:
    _check_write_limit()
    entry = PARSE_CACHE.get(payload.parse_id)
    if entry is None:
        _fail(400, "PARSE_EXPIRED", "本次解析结果已失效", "请重新解析视频后再生成命令（解析结果不落盘、重启即失效）。")

    roots = _current_roots()
    checked = check_output_dir(payload.output_dir, roots, CONFIG.allow_any_output_dir)
    if not checked["ok"]:
        _fail(400, "DIR_INVALID", f"输出目录无效：{checked['reason']}")

    try:
        return build_command(
            entry,
            media_type=payload.media_type,
            format_ids=payload.format_ids,
            output_dir=checked["path"],
            filename=payload.filename,
            use_cookies=payload.use_cookies,
            chrome_profile=payload.chrome_profile,
            conflict_guard=payload.conflict_guard,
            ext_policy=payload.ext_policy,
        )
    except (CommandError, ValidationError) as exc:
        _fail(400, "COMMAND_INVALID", str(exc))
