"""请求体模型（Pydantic v2）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MediaType = Literal["audio", "video_audio", "video"]
FilenameRule = Literal["title", "song"]


class ParseRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    use_cookies: bool = False
    chrome_profile: str = Field(default="", max_length=128)


class SettingsPayload(BaseModel):
    audio_dir: str | None = None
    video_dir: str | None = None
    filename_rule: FilenameRule | None = None
    cookies_default: bool | None = None
    chrome_profile: str | None = Field(default=None, max_length=128)
    # 用户保存的允许根目录（仅限本机普通目录，禁止系统敏感路径）
    allowed_roots: list[str] | None = None


class CheckDirRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class CommandRequest(BaseModel):
    parse_id: str = Field(min_length=1, max_length=64)
    media_type: MediaType
    format_ids: list[str] = Field(min_length=1, max_length=2)
    output_dir: str = Field(min_length=1, max_length=4096)
    filename: str = Field(min_length=1, max_length=200)
    use_cookies: bool = False
    chrome_profile: str = Field(default="", max_length=128)
    conflict_guard: bool = True
    # 输出扩展名策略：auto=按所选格式自动决定；mp4 / mkv 仅在可兼容时允许
    ext_policy: Literal["auto", "mp4", "mkv", "webm", "m4a"] = "auto"
