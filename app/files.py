"""本机目录与文件名处理。

安全边界：
- 目录浏览与输出目录默认限制在「允许根目录」白名单内，realpath 比较防 symlink 逃逸。
- 白名单不允许包含系统目录、用户主目录本身或隐藏目录。
- 只列目录名，不读取文件内容，不返回文件列表。
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .config import CONFIG
from .logging import get_logger, log_event

_log = get_logger("files")

_ILLEGAL_FILENAME = re.compile(r'[/\\:*?"<>|]')
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_MAX_NAME_LEN = 120
_MAX_DIR_ENTRIES = 200

# 明确禁止作为允许根的目录（防敏感路径被加入白名单）
_FORBIDDEN_ROOTS = {
    "/", "/etc", "/System", "/Library", "/usr", "/bin", "/sbin", "/var",
    "/private", "/opt", "/Applications", "/Volumes", "/Users", "/tmp",
    "/dev", "/cores", "/Network", "/net", "/home",
}
_FORBIDDEN_HOME_CHILDREN = {
    "library", "applications", ".ssh", ".config", ".aws", ".gnupg",
    ".workbuddy", "desktop", "documents", "downloads", "movies", "music",
    "pictures", "public",
}


class DirError(ValueError):
    pass


def normalize_dir(raw: str) -> Path:
    raw = (raw or "").strip()
    if not raw or len(raw) > 4096:
        raise DirError("目录路径为空或过长")
    if _CONTROL.search(raw):
        raise DirError("目录路径包含非法控制字符")
    return Path(os.path.expanduser(raw)).resolve()


def _has_hidden_component(path: Path) -> bool:
    return any(part.startswith(".") for part in path.parts if part not in {"/", "~"})


def validate_root_candidate(raw: str) -> Path:
    """校验一个用户想加入白名单的根目录，返回其绝对路径。"""
    path = normalize_dir(raw)
    if not path.is_dir():
        raise DirError("目录不存在或不是文件夹")
    text = str(path)
    if text in _FORBIDDEN_ROOTS or text == str(Path.home()):
        raise DirError("不允许把系统目录或用户主目录整体设为允许根")
    if _has_hidden_component(path):
        raise DirError("不允许把隐藏目录设为允许根")
    home = Path.home()
    try:
        rel = path.relative_to(home)
    except ValueError:
        # 主目录之外的普通目录：额外拒绝一级子目录
        if len(path.parts) <= 2:
            raise DirError("不允许把磁盘根目录设为允许根") from None
        return path
    parts = rel.parts
    if not parts:
        raise DirError("不允许把用户主目录整体设为允许根")
    if parts[0].lower() in {p.lower() for p in _FORBIDDEN_HOME_CHILDREN}:
        raise DirError(f"不允许把 {parts[0]} 设为允许根")
    return path


def resolve_allowed_roots(saved: str | None) -> tuple[Path, ...]:
    """DB 中保存了允许根就使用它，否则回落到服务端配置种子。"""
    if saved and saved.strip():
        result: list[Path] = []
        for item in saved.split(os.pathsep):
            item = item.strip()
            if not item:
                continue
            try:
                root = validate_root_candidate(item)
            except DirError:
                continue
            if root not in result:
                result.append(root)
        if result:
            return tuple(result)
    return CONFIG.allowed_roots


def is_within(path: Path, roots: Iterable[Path]) -> bool:
    real = path.resolve()
    for root in roots:
        try:
            real.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def check_output_dir(raw: str, roots: Iterable[Path], allow_any: bool = False) -> dict[str, Any]:
    """规范化 + 存在性 + 可写性 + 白名单检查。"""
    roots = tuple(roots)
    try:
        path = normalize_dir(raw)
    except DirError as exc:
        return {"ok": False, "path": "", "reason": str(exc)}
    if not path.exists():
        return {"ok": False, "path": str(path), "reason": "目录不存在，请先创建或选择已有目录"}
    if not path.is_dir():
        return {"ok": False, "path": str(path), "reason": "路径不是文件夹"}
    if not os.access(path, os.W_OK | os.X_OK):
        return {"ok": False, "path": str(path), "reason": "目录不可写（请检查 macOS 权限设置）"}
    if not allow_any and not is_within(path, roots):
        return {
            "ok": False,
            "path": str(path),
            "reason": "目录不在允许根路径内（可在「允许根目录」设置中添加）",
        }
    return {"ok": True, "path": str(path), "reason": ""}


def browse_dir(raw: str, roots: Iterable[Path]) -> dict[str, Any]:
    """仅列出允许根内的子目录（不返回文件、不返回隐藏目录）。"""
    roots = tuple(roots)
    path = normalize_dir(raw)
    if not is_within(path, roots):
        raise DirError("该路径不在允许根路径内")
    if not path.is_dir():
        raise DirError("目录不存在或不是文件夹")

    entries: list[dict[str, str]] = []
    warning = ""
    try:
        children = sorted(path.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        # macOS TCC：终端可能未被授予「文件与文件夹」访问权限。
        # 不阻断使用：仍允许选择当前目录，只是列不出子目录。
        children = []
        warning = (
            "无法列出子目录：macOS 可能需要在「系统设置 → 隐私与安全性 → 文件与文件夹」"
            "中给运行本服务的终端授权。可直接输入绝对路径，或点「选择此目录」使用当前目录。"
        )
    for child in children:
        if child.name.startswith(".") or len(entries) >= _MAX_DIR_ENTRIES:
            continue
        try:
            if not child.is_dir():
                continue
            real = child.resolve()
            if not is_within(real, roots):
                continue
        except OSError:
            continue
        entries.append({"name": child.name, "path": str(real)})

    parent: str | None = None
    if path.parent != path and is_within(path.parent, roots):
        parent = str(path.parent)
    return {
        "path": str(path),
        "parent": parent,
        "entries": entries,
        "roots": [str(r) for r in roots],
        "warning": warning,
    }


def create_subdir(parent_raw: str, name: str, roots: Iterable[Path]) -> dict[str, Any]:
    """在允许根内创建一个子目录（不递归、不允许覆盖已有路径）。"""
    roots = tuple(roots)
    parent = normalize_dir(parent_raw)
    if not is_within(parent, roots):
        raise DirError("父目录不在允许根路径内")
    if not parent.is_dir():
        raise DirError("父目录不存在")
    clean = (name or "").strip()
    if not clean or len(clean) > 80 or _CONTROL.search(clean):
        raise DirError("文件夹名称为空或过长")
    if _ILLEGAL_FILENAME.search(clean) or clean in {".", ".."} or clean.startswith("."):
        raise DirError("文件夹名称包含非法字符")
    target = parent / clean
    # 禁止通过 symlink 逃逸：若目标已存在且 resolve 后越界，直接拒绝
    if target.exists() or target.is_symlink():
        raise DirError("同名文件夹已存在")
    if not is_within(target, roots):
        raise DirError("目标路径超出允许根路径")
    target.mkdir(mode=0o755, exist_ok=False)
    return {"path": str(target.resolve()), "name": clean}


def ensure_default_dirs(paths: Iterable[str]) -> None:
    """启动时创建默认输出目录；失败不影响服务启动。"""
    for raw in paths:
        try:
            path = normalize_dir(raw)
            if is_within(path, CONFIG.allowed_roots):
                existed = path.is_dir()
                path.mkdir(parents=True, exist_ok=True, mode=0o755)
                log_event(
                    _log, logging.DEBUG, "dir.default_ready",
                    path=str(path), created=not existed,
                )
            else:
                log_event(_log, logging.DEBUG, "dir.default_skipped", path=str(path), reason="不在允许根路径内")
        except (OSError, DirError) as exc:
            log_event(
                _log, logging.WARNING, "dir.default_failed",
                path=str(raw), error=type(exc).__name__, errno=getattr(exc, "errno", None),
            )


# ---------------------------------------------------------------- 文件名
_BRACKET_RE = re.compile(r"\s*[\(\[【（][^\)\]】）]{0,120}[\)\]】）]")
_NOISE_WORDS = re.compile(
    r"(?i)(official|lyrics?|music\s*video|\bmv\b|\bhd\b|4k|1080p|720p|audio|video|live|"
    r"官方|歌词|高清|现场|字幕)"
)
_TAIL_NOISE = re.compile(r"(?i)\s*[\|｜]\s*(official|lyrics?|mv|hd|4k|music\s*video).*$")
_DASHES = re.compile(r"\s+[\-–—－]\s+")


def _strip_bracket_noise(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return "" if _NOISE_WORDS.search(match.group(0)) else match.group(0)

    return _BRACKET_RE.sub(repl, text)


def clean_filename(title: str | None) -> str:
    """清理标题为合法文件名：只做删减与替换，不编造内容。"""
    if not title:
        return "video"
    text = str(title)
    text = _CONTROL.sub(" ", text)
    text = _ILLEGAL_FILENAME.sub(" ", text)
    text = _WHITESPACE.sub(" ", text).strip()
    text = text.strip(" .")  # macOS / Windows 不允许以点或空格结尾
    if len(text) > _MAX_NAME_LEN:
        text = text[:_MAX_NAME_LEN].rstrip(" .")
    return text or "video"


def guess_song_title(title: str | None) -> dict[str, str]:
    """推测曲名。

    规则（保守、不编造）：
    1. 去掉括号内的官方视频/歌词等噪声以及竖线后的宣传后缀；
    2. 若出现清晰的「曲名 - 艺人」结构（恰好两段、长度合理），取第一段；
    3. 否则返回清理后的完整标题，并明确说明未识别到结构。
    """
    cleaned = clean_filename(title)
    working = _strip_bracket_noise(cleaned)
    working = _TAIL_NOISE.sub("", working)
    working = _WHITESPACE.sub(" ", working).strip().strip(" .-")
    parts = [p.strip() for p in _DASHES.split(working) if p.strip()]
    if len(parts) == 2 and all(1 <= len(p) <= 80 for p in parts):
        candidate = clean_filename(parts[0])
        if candidate and candidate != "video":
            return {
                "filename": candidate,
                "basis": "识别到「曲名 - 艺人」结构，取第一段作为推测曲名（可编辑）",
                "guessed": "1",
            }
    return {
        "filename": clean_filename(working) if working else cleaned,
        "basis": "未识别到清晰的曲名 - 艺人结构，使用清理后的完整标题（不编造）",
        "guessed": "0",
    }


def escape_ytdlp_template(name: str) -> str:
    """转义 yt-dlp -o 模板中的特殊字符。

    ``%`` 在 -o 里是模板变量起始符，必须写成 ``%%`` 才是字面量。
    路径分隔符在此处拒绝（输出目录由 -P 单独控制）。
    """
    if not name or len(name) > 200 or _CONTROL.search(name):
        raise DirError("文件名为空、过长或包含控制字符")
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise DirError("文件名中不得包含路径分隔符")
    if name.strip() != name or name.strip(" .") == "":
        raise DirError("文件名首尾不得为空白或仅由点组成")
    return name.replace("%", "%%")
