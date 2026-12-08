"""接口层测试：TestClient + 假存储，不访问网络、不调用真实 yt-dlp。

需要 httpx（见 requirements-dev.txt）。未安装时整个类自动跳过，
不会让 `unittest discover` 失败。
"""

from __future__ import annotations

import json
import shlex
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

# 兜底：尽量让 import 阶段创建的 SettingsStore 不落在项目 data/ 下。
# 测试真正读写的是下面的假存储，这里只是防止模块导入时新建真实数据库文件。
_TMP = Path(tempfile.mkdtemp(prefix="ytdlp-api-test-"))
_ROOT = _TMP / "roots"
_ROOT.mkdir(parents=True, exist_ok=True)

import os

os.environ.setdefault("YTDLP_DB_PATH", str(_TMP / "settings.db"))
# 接口测试不关心日志输出，压到 WARNING 保持测试报告干净。
os.environ.setdefault("YTDLP_LOG_LEVEL", "WARNING")

try:  # pragma: no cover - 取决于本机是否装了开发依赖
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_TESTCLIENT = True
except Exception:  # pragma: no cover
    _HAS_TESTCLIENT = False

from app.config import CONFIG
from app.db import DEFAULTS


class _FakeStore:
    """内存设置存储：接口测试绝不读写真实 SQLite。"""

    def __init__(self) -> None:
        self.data = dict(DEFAULTS)
        self.schema_version = 1

    def get_all(self) -> dict:
        return dict(self.data)

    def update(self, values: dict) -> dict:
        self.data.update({k: str(v) for k, v in values.items()})
        return dict(self.data)


def _fake_tools() -> dict:
    return {
        "ytdlp": {"ok": True, "version": "2025.01.01", "version_number": "2025.01.01", "version_ok": True},
        "ffmpeg": {"ok": True, "version": "ffmpeg version 7.0"},
        "ffprobe": {"ok": True, "version": "ffprobe version 7.0"},
    }


def _groups() -> dict:
    return {
        "video": [{
            "format_id": "137", "kind": "video", "ext": "mp4", "vcodec": "avc1.640028",
            "acodec": "none", "width": 1920, "height": 1080, "fps": 30.0, "tbr": 4000.0,
            "vbr": 4000.0, "abr": None, "asr": None, "audio_channels": None,
            "format_note": "", "protocol": "https", "language": "",
            "size_bytes": 1000, "size_kind": "exact", "size_label": "精确",
            "best": True, "needs_auth": False, "auth_note": "", "hdr": "", "extra": {},
        }],
        "audio": [{
            "format_id": "140", "kind": "audio", "ext": "m4a", "vcodec": "none",
            "acodec": "mp4a.40.2", "width": None, "height": None, "fps": None, "tbr": 128.0,
            "vbr": None, "abr": 128.0, "asr": 44100.0, "audio_channels": 2.0,
            "format_note": "", "protocol": "https", "language": "",
            "size_bytes": 500, "size_kind": "exact", "size_label": "精确",
            "best": True, "needs_auth": False, "auth_note": "", "hdr": "", "extra": {},
        }],
        "muxed": [],
    }


@unittest.skipUnless(_HAS_TESTCLIENT, "需要 httpx：pip install -r requirements-dev.txt")
class TestApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from app import api as api_module
        from app import files as files_module
        from app.main import app

        cls.api = api_module
        cls.files = files_module
        cls.client = TestClient(app, base_url=f"http://127.0.0.1:{CONFIG.port}")
        cls.fake_config = replace(CONFIG, allowed_roots=(_ROOT,), allow_any_output_dir=False)

    def setUp(self) -> None:
        self.store = _FakeStore()
        patches = [
            mock.patch.object(self.api, "STORE", self.store),
            mock.patch.object(self.api, "CONFIG", self.fake_config),
            mock.patch.object(self.files, "CONFIG", self.fake_config),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # 清空工具探测缓存，避免跨用例串数据
        self.api._TOOLS_CACHE["data"] = None
        self.api._TOOLS_CACHE["at"] = 0.0

    # ---------------------------------------------------------------- 工具
    def _token(self) -> str:
        with mock.patch.object(self.api, "probe_tools", _fake_tools):
            r = self.client.get("/api/bootstrap")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["csrf_token"]

    def _post(self, path: str, payload: dict, token: str | None = None, headers: dict | None = None):
        h = {"Content-Type": "application/json"}
        if token:
            h["X-CSRF-Token"] = token
        if headers:
            h.update(headers)
        return self.client.post(path, content=json.dumps(payload), headers=h)

    # ---------------------------------------------------------------- 基础
    def test_health(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["host"], "127.0.0.1")

    def test_bootstrap_shape(self) -> None:
        with mock.patch.object(self.api, "probe_tools", _fake_tools):
            r = self.client.get("/api/bootstrap")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        for key in ("csrf_token", "app_version", "schema_version", "tools", "settings", "allowed_roots"):
            self.assertIn(key, d)
        self.assertEqual(d["schema_version"], 1)
        self.assertTrue(d["csrf_token"])
        self.assertEqual(d["allowed_roots"], [str(_ROOT)])

    def test_security_headers(self) -> None:
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        csp = r.headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

    def test_static_no_cache(self) -> None:
        r = self.client.get("/static/styles.css")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-cache, must-revalidate")
        self.assertTrue(r.headers.get("etag") or r.headers.get("last-modified"))

    def test_host_rejected(self) -> None:
        r = self.client.get("/api/health", headers={"host": "evil.example.com"})
        self.assertEqual(r.status_code, 403)

    def test_csrf_required(self) -> None:
        r = self._post("/api/settings", {"filename_rule": "song"})
        self.assertEqual(r.status_code, 403)

    # ---------------------------------------------------------------- 设置与目录
    def test_settings_roundtrip(self) -> None:
        token = self._token()
        r = self._post("/api/settings", {"audio_dir": str(_ROOT), "filename_rule": "song"}, token)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["filename_rule"], "song")

    def test_settings_rejects_outside_dir(self) -> None:
        token = self._token()
        r = self._post("/api/settings", {"audio_dir": str(_TMP / "outside")}, token)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"]["code"], "DIR_INVALID")

    def test_check_dir(self) -> None:
        token = self._token()
        ok = self._post("/api/check-dir", {"path": str(_ROOT)}, token)
        self.assertTrue(ok.json()["ok"])
        missing = self._post("/api/check-dir", {"path": str(_ROOT / "missing")}, token)
        self.assertFalse(missing.json()["ok"])
        self.assertIn("不存在", missing.json()["reason"])

    def test_dirs_browse_and_create(self) -> None:
        token = self._token()
        r = self._post("/api/dirs", {"path": str(_ROOT)}, token)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("entries", r.json())

        created = self._post("/api/dirs/create", {"parent": str(_ROOT), "name": "测试目录"}, token)
        self.assertEqual(created.status_code, 200, created.text)
        self.assertTrue(Path(created.json()["path"]).is_dir())

    def test_dirs_rejects_escape(self) -> None:
        token = self._token()
        r = self._post("/api/dirs", {"path": "/etc"}, token)
        self.assertEqual(r.status_code, 400)

    # ---------------------------------------------------------------- 解析
    def test_parse_ok_passthrough(self) -> None:
        token = self._token()
        fake = {
            "parse_id": "p1",
            "video": {"title": "t"},
            "formats": {"audio": [], "video": [], "muxed": []},
            "counts": {"audio": 0, "video": 0, "muxed": 0},
            "auth": {"required": False, "source": "", "hint": "", "cookies_used": False},
            "suggested_names": {"title": "t"},
        }
        with mock.patch.object(self.api, "do_parse", return_value=fake):
            r = self._post("/api/parse", {"url": "https://example.com/v", "use_cookies": False, "chrome_profile": ""}, token)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["parse_id"], "p1")

    def test_parse_error_has_summary_and_detail(self) -> None:
        from app.ytdlp import ParseError

        token = self._token()
        err = ParseError("NETWORK_ERROR", "网络访问失败", "请检查网络", detail="ERROR: 原始摘要已脱敏")
        with mock.patch.object(self.api, "do_parse", side_effect=err):
            r = self._post("/api/parse", {"url": "https://example.com/v", "use_cookies": False, "chrome_profile": ""}, token)
        self.assertEqual(r.status_code, 400)
        d = r.json()["detail"]
        self.assertEqual(d["code"], "NETWORK_ERROR")
        self.assertEqual(d["message"], "网络访问失败")
        self.assertEqual(d["detail"], "ERROR: 原始摘要已脱敏")

    # ---------------------------------------------------------------- 命令
    def test_command_roundtrip(self) -> None:
        from app.ytdlp import PARSE_CACHE

        self.addCleanup(PARSE_CACHE._data.clear)  # noqa: SLF001 - 测试清理
        entry = PARSE_CACHE.put("https://example.com/watch?v=abc", _groups())
        token = self._token()
        payload = {
            "parse_id": entry.parse_id,
            "media_type": "video_audio",
            "format_ids": ["137", "140"],
            "output_dir": str(_ROOT),
            "filename": "100% 测试 '标题'",
            "use_cookies": False,
            "chrome_profile": "",
            "conflict_guard": True,
            "ext_policy": "auto",
        }
        r = self._post("/api/command", payload, token)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(shlex.split(d["command"]), d["argv"])
        self.assertIn("--no-overwrites", d["argv"])
        self.assertIn("--no-playlist", d["argv"])
        self.assertEqual(d["merge_container"], "mp4")

    def test_command_unknown_parse_id(self) -> None:
        token = self._token()
        payload = {
            "parse_id": "does-not-exist",
            "media_type": "audio",
            "format_ids": ["140"],
            "output_dir": str(_ROOT),
            "filename": "x",
            "use_cookies": False,
            "chrome_profile": "",
            "conflict_guard": True,
            "ext_policy": "auto",
        }
        r = self._post("/api/command", payload, token)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"]["code"], "PARSE_EXPIRED")


class TestDnsGuard(unittest.TestCase):
    """DNS 解析后校验：防域名指向内网的 SSRF / rebinding。"""

    def test_private_resolution_rejected(self) -> None:
        from app.security import ValidationError, assert_host_is_public

        with mock.patch(
            "app.security.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("192.168.1.10", 0))],
        ):
            with self.assertRaises(ValidationError):
                assert_host_is_public("https://evil.example.com/x")

    def test_loopback_ipv6_rejected(self) -> None:
        from app.security import ValidationError, assert_host_is_public

        with mock.patch(
            "app.security.socket.getaddrinfo",
            return_value=[(10, 1, 6, "", ("::1", 0, 0, 0))],
        ):
            with self.assertRaises(ValidationError):
                assert_host_is_public("https://evil.example.com/x")

    def test_public_resolution_passes(self) -> None:
        from app.security import assert_host_is_public

        with mock.patch(
            "app.security.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 0))],
        ):
            assert_host_is_public("https://example.com/x")

    def test_resolution_failure_does_not_block(self) -> None:
        from app.security import assert_host_is_public

        # 离线或域名不存在时交给 yt-dlp 报错，不在本地误伤
        with mock.patch("app.security.socket.getaddrinfo", side_effect=OSError):
            assert_host_is_public("https://example.com/x")


if __name__ == "__main__":
    unittest.main(verbosity=2)
