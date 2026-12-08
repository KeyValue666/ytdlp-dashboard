"""zsh 命令生成（只生成，绝不执行）。

安全措施：
- format ID 必须命中本次解析缓存中的白名单，不允许前端伪造；
- 输出目录、文件名在 API 层完成规范化与校验后才传入；
- 所有 argv 元素经 shlex.quote 转义生成可复制命令，后端不执行该字符串；
- 原始 URL 取自服务端已校验的缓存，不信任前端回传。
"""

from __future__ import annotations

import logging
import shlex
from typing import Any

from .files import DirError, escape_ytdlp_template
from .logging import get_logger, log_event, mask_argv
from .security import validate_chrome_profile
from .ytdlp import YTDLP_BIN, CacheEntry

_log = get_logger("command")

# MP4 只接受这些实际编码组合，避免为追求 .mp4 扩展名强行合并不兼容的流
_MP4_VIDEO_PREFIXES = ("avc1", "avc", "h264", "hvc1", "hev1", "h265")
_MP4_AUDIO_PREFIXES = ("mp4a", "aac", "ac-3", "eac-3")
_WEBM_VIDEO_PREFIXES = ("vp8", "vp9", "av01", "av1")
_WEBM_AUDIO_PREFIXES = ("opus", "vorbis")


class CommandError(ValueError):
    pass


def _codec(value: Any) -> str:
    return str(value or "").strip().lower()


def _matches(codec: str, prefixes: tuple[str, ...]) -> bool:
    return any(codec.startswith(p) for p in prefixes)


def _mp4_compatible(video: dict[str, Any], audio: dict[str, Any]) -> bool:
    return _matches(_codec(video.get("vcodec")), _MP4_VIDEO_PREFIXES) and _matches(
        _codec(audio.get("acodec")), _MP4_AUDIO_PREFIXES
    )


def _webm_compatible(video: dict[str, Any], audio: dict[str, Any]) -> bool:
    return _matches(_codec(video.get("vcodec")), _WEBM_VIDEO_PREFIXES) and _matches(
        _codec(audio.get("acodec")), _WEBM_AUDIO_PREFIXES
    )


def decide_container(
    video: dict[str, Any], audio: dict[str, Any], ext_policy: str = "auto"
) -> dict[str, Any]:
    """根据 yt-dlp 实际返回的编码字段决定合并容器。"""
    vcodec = _codec(video.get("vcodec"))
    acodec = _codec(audio.get("acodec"))
    if _mp4_compatible(video, audio):
        auto = "mp4"
        reason = f"视频编码 {vcodec} 与音频编码 {acodec} 均为 MP4 兼容组合，优先使用 MP4"
    else:
        auto = "mkv"
        reason = (
            f"视频编码 {vcodec} 与音频编码 {acodec} 不属于 MP4 兼容组合；"
            "使用 MKV 以正确封装，不为了 .mp4 扩展名强制不兼容容器"
        )

    chosen = auto if ext_policy == "auto" else ext_policy
    if chosen == "mp4" and auto != "mp4":
        raise CommandError(
            f"所选编码组合不兼容 MP4（{reason}）。请改用 MKV 或「自动」策略，应用不会强制输出 .mp4。"
        )
    if chosen == "webm" and not _webm_compatible(video, audio):
        raise CommandError(
            f"所选编码组合不兼容 WebM（视频 {vcodec} / 音频 {acodec}）。请改用 MKV 或「自动」策略。"
        )
    if chosen == "m4a":
        raise CommandError("合并音视频时不能指定 m4a 容器；m4a 仅适用于「仅音频」。")
    if chosen not in {"mp4", "mkv", "webm"}:
        raise CommandError("不支持的合并容器策略")
    return {"container": chosen, "reason": reason, "auto": auto}


def _validate_selection(
    entry: CacheEntry, media_type: str, format_ids: list[str]
) -> tuple[list[dict[str, Any]], bool]:
    """返回 (选中的格式对象列表, 是否需要合并)。"""
    ids = [str(f).strip() for f in format_ids]
    if not ids or len(ids) > 2 or len(set(ids)) != len(ids):
        raise CommandError("格式选择不合法（需 1 个格式，或 1 视频流 + 1 音频流）")
    selected: list[dict[str, Any]] = []
    for fid in ids:
        item = entry.find(fid)
        if item is None:
            raise CommandError("所选格式不在本次解析结果中，请重新解析视频")
        selected.append(item)

    if media_type == "audio":
        if len(selected) != 1 or selected[0]["kind"] != "audio":
            raise CommandError("「仅音频」只能选择纯音频流")
        return selected, False

    if media_type == "video":
        if len(selected) != 1 or selected[0]["kind"] != "video":
            raise CommandError("「仅视频」只能选择纯视频流")
        return selected, False

    # video_audio
    if len(selected) == 1:
        item = selected[0]
        if item["kind"] == "muxed":
            return selected, False
        raise CommandError("「视频加音频」若只选 1 个格式，必须选择已含音视频的合并格式")
    kinds = [x["kind"] for x in selected]
    if kinds == ["video", "audio"]:
        return selected, True
    if kinds == ["audio", "video"]:
        return [selected[1], selected[0]], True
    raise CommandError("「视频加音频」需要选择 1 个视频流 + 1 个音频流，或 1 个合并格式")


def build_command(
    entry: CacheEntry,
    *,
    media_type: str,
    format_ids: list[str],
    output_dir: str,
    filename: str,
    use_cookies: bool,
    chrome_profile: str,
    conflict_guard: bool,
    ext_policy: str,
) -> dict[str, Any]:
    """生成完整 zsh 命令字符串与结构化明细。"""
    selected, need_merge = _validate_selection(entry, media_type, format_ids)
    try:
        profile = validate_chrome_profile(chrome_profile)
        template_name = escape_ytdlp_template(filename)
    except (DirError, ValueError) as exc:
        log_event(_log, logging.WARNING, "command.invalid", media=media_type, reason=str(exc))
        raise CommandError(str(exc)) from None

    log_event(
        _log, logging.DEBUG, "command.selection",
        media=media_type,
        ids="+".join(str(x.get("format_id")) for x in selected),
        kinds="+".join(str(x.get("kind")) for x in selected),
        merge=need_merge, profile=profile or None,
    )

    if not output_dir:
        raise CommandError("输出目录为空")

    merge_info: dict[str, Any] = {"container": None, "reason": "", "auto": None}
    expected_ext = str(selected[0].get("ext") or "unknown")
    if need_merge:
        merge_info = decide_container(selected[0], selected[1], ext_policy)
        expected_ext = merge_info["container"]
    elif ext_policy != "auto":
        # 非合并场景：只允许与实际格式一致的扩展名策略，避免强制改容器
        if ext_policy != expected_ext.lower():
            raise CommandError(
                f"所选格式的实际扩展名为 .{expected_ext}，不能强制指定 .{ext_policy}。"
                "请改用「自动」策略，应用不会为追求扩展名改变容器。"
            )

    selector = "+".join(item["format_id"] for item in selected)
    output_template = template_name
    if conflict_guard:
        output_template += " [%(id)s]"  # yt-dlp 模板变量，非 shell，无需转义
    output_template += ".%(ext)s"

    log_event(
        _log, logging.DEBUG, "command.container",
        auto=merge_info["auto"], chosen=merge_info["container"],
        ext_policy=ext_policy, expected_ext=expected_ext,
        reason=merge_info["reason"] or None,
    )

    argv: list[str] = [YTDLP_BIN]
    if use_cookies:
        argv += ["--cookies-from-browser", f"chrome:{profile}" if profile else "chrome"]
    argv += [
        "-f", selector,
        "-P", output_dir,
        "-o", output_template,
    ]
    if need_merge:
        argv += ["--merge-output-format", merge_info["container"]]
    argv += [
        "--no-overwrites",
        "--no-playlist",
        entry.url,
    ]

    command = " ".join(shlex.quote(part) for part in argv)

    # 自检：生成的可复制命令必须能被 shlex 反解回完全相同的 argv。
    # 正常路径不会触发；一旦触发说明转义有缺陷，宁可报错也不返回错命令。
    try:
        roundtrip = shlex.split(command)
    except ValueError as exc:
        log_event(_log, logging.ERROR, "command.roundtrip_failed", reason=str(exc), selector=selector)
        raise CommandError(f"生成的命令无法被 shell 正确解析：{exc}") from None
    if roundtrip != argv:
        log_event(
            _log, logging.ERROR, "command.roundtrip_mismatch",
            argv_len=len(argv), roundtrip_len=len(roundtrip), selector=selector,
        )
        raise CommandError("生成的命令与参数数组不一致，已拒绝返回（内部一致性校验失败）")

    log_event(
        _log,
        logging.DEBUG,
        "command.built",
        selector=selector, need_merge=need_merge,
        container=merge_info["container"] or None,
        cmd_len=len(command), argv_len=len(argv),
        argv=mask_argv(argv),
    )

    notes = [
        "命令仅生成、不会在网页或后台执行下载；复制到 macOS zsh 终端后由你手动运行。",
        "已启用 --no-overwrites 防覆盖；" + (
            "输出模板附加 [%(id)s] 视频 ID 作为冲突保护。" if conflict_guard else "未附加冲突保护，请自行确认同名文件。"
        ),
    ]
    if need_merge:
        notes.append(f"合并容器判定：{merge_info['reason']}")
    if use_cookies:
        notes.append("已启用 --cookies-from-browser：Cookie 由本机 yt-dlp 从本机 Chrome 读取，应用不接触 Cookie 内容。")

    return {
        "command": command,
        "argv": argv,
        "selector": selector,
        "media_type": media_type,
        "format_ids": [x["format_id"] for x in selected],
        "merge_container": merge_info["container"],
        "container_reason": merge_info["reason"],
        "auto_container": merge_info["auto"],
        "expected_ext": expected_ext,
        "output_dir": output_dir,
        "output_template": output_template,
        "notes": notes,
    }
