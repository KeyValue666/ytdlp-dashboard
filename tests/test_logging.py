"""日志模块测试：脱敏、请求 ID、级别开关、接口埋点。

不访问网络、不启动子进程；集成用例用 TestClient + 内存假存储。
"""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = Path(tempfile.mkdtemp(prefix="ytdlp-log-test-"))
os.environ.setdefault("YTDLP_DB_PATH", str(_TMP / "settings.db"))
# 测试默认安静；需要断言的用例自己把 logger 调到 DEBUG。
os.environ.setdefault("YTDLP_LOG_LEVEL", "WARNING")

try:  # pragma: no cover - 取决于本机是否装了开发依赖
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_TESTCLIENT = True
except Exception:  # pragma: no cover
    _HAS_TESTCLIENT = False

from app.config import CONFIG
from app.db import DEFAULTS
from app.logging import (
    LOGGER_NAME,
    RedactFilter,
    bind_request_id,
    build_formatter,
    get_logger,
    kv,
    log_event,
    mask_argv,
    mask_text,
    mask_url,
    reset_request_id,
)


class MaskTests(unittest.TestCase):
    def test_mask_url_hides_path_and_query(self) -> None:
        out = mask_url("https://www.youtube.com/watch?v=abc123&sig=SECRET")
        self.assertIn("www.youtube.com", out)
        for leaked in ("watch", "abc123", "sig", "SECRET"):
            self.assertNotIn(leaked, out)

    def test_mask_url_keeps_port(self) -> None:
        self.assertIn(":8443", mask_url("http://example.com:8443/a/b"))

    def test_mask_url_on_non_url(self) -> None:
        self.assertTrue(mask_url("just-text").startswith("<"))
        self.assertNotIn("just-text", mask_url("just-text"))

    def test_mask_text_redacts_sensitive_values(self) -> None:
        out = mask_text("token=abcdef123456 cookie=sessionid999 password=hunter2")
        for leaked in ("abcdef123456", "sessionid999", "hunter2"):
            self.assertNotIn(leaked, out)

    def test_mask_text_scrubs_url_inside_sentence(self) -> None:
        out = mask_text("failed at https://a.com/x?y=1 then exit")
        self.assertIn("a.com", out)
        self.assertNotIn("y=1", out)

    def test_mask_argv_keeps_flags_and_selector(self) -> None:
        argv = [
            "yt-dlp", "-f", "248+251", "-o", "name [%(id)s].%(ext)s",
            "https://x.com/v/1?t=2",
        ]
        out = mask_argv(argv)
        self.assertIn("248+251", out)
        self.assertIn("%(id)s", out)
        self.assertNotIn("t=2", out)

    def test_kv_hides_sensitive_keys(self) -> None:
        out = kv(csrf_token="abcdef", authorization="Bearer zzz", path="/tmp/a")
        self.assertIn("csrf_token=<hidden len=6>", out)
        self.assertIn("authorization=<hidden", out)
        self.assertIn("path=/tmp/a", out)

    def test_kv_quotes_value_with_space(self) -> None:
        self.assertIn('path="/tmp/a b"', kv(path="/tmp/a b"))


class FormatterAndFilterTests(unittest.TestCase):
    def _sink(self) -> tuple[logging.Logger, io.StringIO]:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(build_formatter())
        handler.addFilter(RedactFilter())
        logger = logging.getLogger(f"{LOGGER_NAME}.sink")
        logger.handlers = [handler]
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        self.addCleanup(lambda: logger.handlers.clear())
        return logger, stream

    def test_filter_scrubs_url_in_free_text(self) -> None:
        logger, stream = self._sink()
        logger.info("raw https://site.com/path?token=SECRET happened")
        out = stream.getvalue()
        self.assertIn("site.com", out)
        self.assertNotIn("SECRET", out)

    def test_bound_request_id_appears_in_line(self) -> None:
        logger, stream = self._sink()
        token = bind_request_id("abcd1234efgh")
        try:
            logger.info("hello")
        finally:
            reset_request_id(token)
        self.assertIn("[abcd1234efgh]", stream.getvalue())

    def test_missing_request_id_renders_dash(self) -> None:
        logger, stream = self._sink()
        logger.info("hello")
        self.assertIn("[-]", stream.getvalue())

    def test_log_event_is_noop_when_level_disabled(self) -> None:
        logger, stream = self._sink()
        logger.setLevel(logging.WARNING)
        log_event(logger, logging.DEBUG, "hidden", a=1)
        self.assertEqual(stream.getvalue(), "")

    def test_setup_logging_is_idempotent(self) -> None:
        from app import logging as app_logging

        app_logging.setup_logging()
        before = len(logging.getLogger(LOGGER_NAME).handlers)
        app_logging.setup_logging()
        self.assertEqual(len(logging.getLogger(LOGGER_NAME).handlers), before)
        self.assertGreaterEqual(before, 1)


def _fake_parse_result() -> dict:
    return {
        "parse_id": "pid1234567890",
        "video": {"is_playlist": False, "source": "Youtube"},
        "auth": {"required": False},
        "counts": {"audio": 2, "video": 3, "muxed": 1},
    }


class _FakeStore:
    def __init__(self) -> None:
        self.data = dict(DEFAULTS)
        self.schema_version = 1

    def get_all(self) -> dict:
        return dict(self.data)

    def update(self, values: dict) -> dict:
        self.data.update({k: str(v) for k, v in values.items()})
        return dict(self.data)


@unittest.skipUnless(_HAS_TESTCLIENT, "需要 httpx：pip install -r requirements-dev.txt")
class ApiLoggingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from app import api as api_module
        from app.main import app

        cls.api = api_module
        cls.client = TestClient(app, base_url=f"http://127.0.0.1:{CONFIG.port}")

    def setUp(self) -> None:
        store = _FakeStore()
        patcher = mock.patch.object(self.api, "STORE", store)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api._TOOLS_CACHE["data"] = None
        self.api._TOOLS_CACHE["at"] = 0.0

        self.stream = io.StringIO()
        handler = logging.StreamHandler(self.stream)
        handler.setFormatter(build_formatter())
        handler.addFilter(RedactFilter())
        self.logger = logging.getLogger(LOGGER_NAME)
        self._old_level = self.logger.level
        self.logger.addHandler(handler)
        self.logger.setLevel(logging.DEBUG)
        self.addCleanup(self._detach, handler)

    def _detach(self, handler: logging.Handler) -> None:
        self.logger.removeHandler(handler)
        self.logger.setLevel(self._old_level)

    def _token(self) -> str:
        with mock.patch.object(self.api, "probe_tools", lambda: {"ytdlp": {"ok": True, "version": "2026.01.01"}}):
            r = self.client.get("/api/bootstrap")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["csrf_token"]

    def test_request_line_carries_status_and_request_id(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers.get("x-request-id"))
        out = self.stream.getvalue()
        self.assertIn("http.request", out)
        self.assertIn("status=200", out)
        self.assertIn("path=/api/health", out)

    def test_csrf_rejection_logged_without_token_value(self) -> None:
        r = self.client.post(
            "/api/settings", content="{}", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(r.status_code, 403)
        out = self.stream.getvalue()
        self.assertIn("guard.csrf_rejected", out)
        self.assertIn("header_present=False", out)

    def test_parse_log_masks_url(self) -> None:
        token = self._token()
        payload = {"url": "https://youtube.com/watch?v=SECRETID&sig=zzz", "use_cookies": False}
        with mock.patch.object(self.api, "do_parse", return_value=_fake_parse_result()):
            r = self.client.post(
                "/api/parse",
                content=json.dumps(payload),
                headers={"Content-Type": "application/json", "X-CSRF-Token": token},
            )
        self.assertEqual(r.status_code, 200, r.text)
        out = self.stream.getvalue()
        self.assertIn("parse.start", out)
        self.assertIn("parse.ok", out)
        self.assertIn("youtube.com", out)
        self.assertNotIn("SECRETID", out)
        self.assertNotIn("sig=zzz", out)

    def test_parse_failure_logs_code_and_detail_length_only(self) -> None:
        from app.ytdlp import ParseError

        token = self._token()
        err = ParseError("NETWORK_ERROR", "网络访问失败", "检查网络", detail="raw stderr text")
        payload = {"url": "https://example.com/v/1", "use_cookies": False}
        with mock.patch.object(self.api, "do_parse", side_effect=err):
            r = self.client.post(
                "/api/parse",
                content=json.dumps(payload),
                headers={"Content-Type": "application/json", "X-CSRF-Token": token},
            )
        self.assertEqual(r.status_code, 400)
        out = self.stream.getvalue()
        self.assertIn("parse.failed", out)
        self.assertIn("code=NETWORK_ERROR", out)
        self.assertIn("detail_len=15", out)
        # 脱敏原文只允许出现在响应里，不允许进日志
        self.assertNotIn("raw stderr text", out)

    def test_command_log_contains_selector_not_url(self) -> None:
        token = self._token()
        entry = mock.Mock()
        entry.url = "https://youtube.com/watch?v=SECRETID"
        payload = {
            "parse_id": "pid1234567890",
            "media_type": "video",
            "format_ids": ["137"],
            "output_dir": str(_TMP),
            "filename": "demo",
            "use_cookies": False,
            "chrome_profile": "",
            "conflict_guard": True,
            "ext_policy": "auto",
        }
        fake_result = {
            "command": "yt-dlp -f 137 https://youtube.com/watch?v=SECRETID",
            "selector": "137",
            "merge_container": None,
            "expected_ext": "mp4",
            "output_dir": str(_TMP),
            "output_template": "demo.%(ext)s",
        }
        with mock.patch.object(self.api.PARSE_CACHE, "get", return_value=entry), \
                mock.patch.object(self.api, "check_output_dir", return_value={"ok": True, "path": str(_TMP)}), \
                mock.patch.object(self.api, "build_command", return_value=fake_result):
            r = self.client.post(
                "/api/command",
                content=json.dumps(payload),
                headers={"Content-Type": "application/json", "X-CSRF-Token": token},
            )
        self.assertEqual(r.status_code, 200, r.text)
        out = self.stream.getvalue()
        self.assertIn("command.ok", out)
        self.assertIn("selector=137", out)
        self.assertNotIn("SECRETID", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
