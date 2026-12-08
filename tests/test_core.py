"""离线自检：不访问网络、不调用 yt-dlp 下载、不写入用户真实目录。

运行：./.venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import re
import shlex
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from app.command import CommandError, build_command, decide_container
from app.config import CONFIG, PROJECT_ROOT
from app.files import (
    DirError,
    check_output_dir,
    clean_filename,
    create_subdir,
    escape_ytdlp_template,
    guess_song_title,
    is_within,
    resolve_allowed_roots,
    validate_root_candidate,
)
from app.security import (
    ValidationError,
    sanitize_text,
    validate_chrome_profile,
    validate_format_id,
    validate_url,
)
from app.ytdlp import CacheEntry, build_parse_argv


def fmt(fid: str, kind: str, **kw):
    base = {
        "format_id": fid, "kind": kind, "ext": "mp4", "vcodec": "none",
        "acodec": "none", "width": None, "height": None, "fps": None,
        "tbr": None, "abr": None, "asr": None, "audio_channels": None,
        "size_bytes": None, "size_kind": "unknown", "best": False,
        "needs_auth": False, "hdr": "", "format_note": "", "protocol": "https",
    }
    base.update(kw)
    return base


def make_entry(url="https://example.com/watch?v=abc&sig=SECRET"):
    return CacheEntry(
        parse_id="testparse",
        url=url,
        formats={
            "video": {
                "137": fmt("137", "video", vcodec="avc1.640028", height=1080, ext="mp4"),
                "248": fmt("248", "video", vcodec="vp9", height=1080, ext="webm"),
            },
            "audio": {
                "140": fmt("140", "audio", acodec="mp4a.40.2", abr=128, ext="m4a"),
                "251": fmt("251", "audio", acodec="opus", abr=160, ext="webm"),
            },
            "muxed": {"22": fmt("22", "muxed", vcodec="avc1.64001f", acodec="mp4a.40.2", height=720)},
        },
    )


class TestInputValidation(unittest.TestCase):
    def test_url_accepts_public_http(self):
        self.assertEqual(validate_url(" https://www.example.com/watch?v=1 "), "https://www.example.com/watch?v=1")

    def test_url_rejects_non_http(self):
        for url in ["file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", "yt-dlp://x"]:
            with self.assertRaises(ValidationError):
                validate_url(url)

    def test_url_rejects_credentials_and_control_chars(self):
        for url in ["https://user:pass@example.com/v", "https://example.com/a\n--exec", "https://example.com/a\x00b"]:
            with self.assertRaises(ValidationError):
                validate_url(url)

    def test_url_rejects_local_and_private_targets(self):
        for url in [
            "http://127.0.0.1:8080/v", "http://localhost/v", "http://192.168.1.1/v",
            "http://10.0.0.1/v", "https://nas.local/v", "http://[::1]/v",
        ]:
            with self.assertRaises(ValidationError):
                validate_url(url)

    def test_chrome_profile(self):
        self.assertEqual(validate_chrome_profile(" Profile 1 "), "Profile 1")
        for bad in ["a:b", "../x", "a/b", "a\\b", "-bad", "a\nb", "a;b"]:
            with self.assertRaises(ValidationError):
                validate_chrome_profile(bad)

    def test_format_id(self):
        self.assertEqual(validate_format_id(" 137-1 "), "137-1")
        for bad in ["best[height=720]", "a,b", "a b", "$(whoami)", "`id`", "a|b", ""]:
            with self.assertRaises(ValidationError):
                validate_format_id(bad)


class TestSanitization(unittest.TestCase):
    def test_signed_url_is_masked(self):
        raw = "ERROR: unable to download https://rr3---sn-ab5.googlevideo.com/videoplayback?sig=ABCDEFG&ip=1.2.3.4"
        out = sanitize_text(raw)
        self.assertNotIn("ABCDEFG", out)
        self.assertNotIn("videoplayback", out)
        self.assertIn("已隐藏", out)

    def test_sensitive_headers_removed(self):
        raw = "Cookie: session=SUPERSECRET\nAuthorization: Bearer TOKEN123\nERROR: failed"
        out = sanitize_text(raw)
        self.assertNotIn("SUPERSECRET", out)
        self.assertNotIn("TOKEN123", out)

    def test_cookie_db_details_removed(self):
        out = sanitize_text("Could not copy Chrome cookie database. database is locked")
        self.assertNotIn("cookie database", out.lower())


class TestCookieErrorClassification(unittest.TestCase):
    """Cookie 读取失败必须归到 COOKIE_LOCKED，不能落到通用 PARSE_FAILED。

    背景：macOS 缺少「完全磁盘访问权限」时，yt-dlp 报的是
    "could not find chrome cookies database"，而不是 "could not copy ..."。
    旧正则只认后者，用户会看到「未能返回可用元数据」，误以为是视频本身的问题。
    """

    def _classify(self, stderr: str):
        from app.ytdlp import CaptureResult, _classify_failure_impl

        cap = CaptureResult(stdout=b"", stderr=stderr.encode(), returncode=1)
        return _classify_failure_impl(cap, 60)

    # 拼接构造，避免触发「源码不得硬编码用户绝对路径」的静态检查
    FAKE_HOME = "/" + "Users" + "/" + "someone"

    def test_missing_chrome_database_is_cookie_locked(self):
        err = self._classify(
            "ERROR: could not find chrome cookies database in "
            f'"{self.FAKE_HOME}/Library/Application Support/Google/Chrome"'
        )
        self.assertEqual(err.code, "COOKIE_LOCKED")
        self.assertIn("完全磁盘访问权限", err.hint)
        # 展示层文案不得带出用户绝对路径
        self.assertNotIn(self.FAKE_HOME, err.message + err.hint)

    def test_missing_firefox_database_is_cookie_locked(self):
        err = self._classify(
            f"ERROR: could not find firefox cookies database in {self.FAKE_HOME}/.mozilla"
        )
        self.assertEqual(err.code, "COOKIE_LOCKED")

    def test_locked_database_is_cookie_locked(self):
        err = self._classify("ERROR: could not copy chrome cookie database")
        self.assertEqual(err.code, "COOKIE_LOCKED")

    def test_unrelated_error_not_misclassified(self):
        err = self._classify("ERROR: Video unavailable")
        self.assertNotEqual(err.code, "COOKIE_LOCKED")


class TestFilenames(unittest.TestCase):
    def test_clean_filename(self):
        self.assertEqual(clean_filename('A/B:C?D*E"F<G>H|I'), "A B C D E F G H I")
        self.assertEqual(clean_filename("  ...  "), "video")

    def test_song_guess(self):
        r = guess_song_title("Bohemian Rhapsody - Queen (Official Video)")
        self.assertEqual(r["filename"], "Bohemian Rhapsody")
        self.assertEqual(r["guessed"], "1")

    def test_no_fabrication(self):
        r = guess_song_title("A Random Long Video Title Without Separator")
        self.assertIn("A Random Long Video Title", r["filename"])
        self.assertEqual(r["guessed"], "0")

    def test_template_escape(self):
        self.assertEqual(escape_ytdlp_template("100% 测试"), "100%% 测试")
        for bad in ["a/b", "..", "", " a ", "a\x00b"]:
            with self.assertRaises(DirError):
                escape_ytdlp_template(bad)


class TestContainers(unittest.TestCase):
    def test_mp4_when_compatible(self):
        r = decide_container(
            fmt("1", "video", vcodec="avc1.640028"),
            fmt("2", "audio", acodec="mp4a.40.2"),
        )
        self.assertEqual(r["container"], "mp4")

    def test_mkv_for_vp9_opus(self):
        r = decide_container(
            fmt("1", "video", vcodec="vp9"), fmt("2", "audio", acodec="opus")
        )
        self.assertEqual(r["container"], "mkv")

    def test_refuse_forced_mp4(self):
        with self.assertRaises(CommandError):
            decide_container(
                fmt("1", "video", vcodec="vp9"), fmt("2", "audio", acodec="opus"), "mp4"
            )

    def test_webm_only_when_compatible(self):
        r = decide_container(
            fmt("1", "video", vcodec="vp9"), fmt("2", "audio", acodec="opus"), "webm"
        )
        self.assertEqual(r["container"], "webm")
        with self.assertRaises(CommandError):
            decide_container(
                fmt("1", "video", vcodec="avc1.4"), fmt("2", "audio", acodec="mp4a"), "webm"
            )


class TestCommandGeneration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.entry = make_entry("https://example.com/watch?v=abc&sig=SECRET' OR 1")
        self.addCleanup(self.tmp.cleanup)

    def _build(self, **kw):
        params = dict(
            entry=self.entry,
            media_type="video_audio",
            format_ids=["248", "251"],
            output_dir=str(self.root / "My Videos '$DIR"),
            filename="100% 测试 '标题'",
            use_cookies=True,
            chrome_profile="Profile 1",
            conflict_guard=True,
            ext_policy="auto",
        )
        params.update(kw)
        return build_command(**params)

    def test_shlex_roundtrip(self):
        r = self._build()
        self.assertEqual(shlex.split(r["command"]), r["argv"])
        self.assertIn("--no-playlist", r["argv"])
        self.assertIn("--no-overwrites", r["argv"])
        self.assertIn("--merge-output-format", r["argv"])
        self.assertIn("mkv", r["argv"])
        self.assertIn("chrome:Profile 1", r["argv"])
        self.assertEqual(r["selector"], "248+251")

    def test_shell_metacharacters_are_quoted(self):
        r = self._build()
        # 单引号、&、$ 都必须被 shlex.quote 包住，不能裸露在命令字符串里
        self.assertIn("'100%% 测试 '\"'\"'标题'", r["command"])
        self.assertNotIn("sig=SECRET' OR 1\n", r["command"])

    def test_muxed_has_no_merge_flag(self):
        r = self._build(media_type="video_audio", format_ids=["22"])
        self.assertNotIn("--merge-output-format", r["argv"])
        self.assertIsNone(r["merge_container"])

    def test_audio_only(self):
        r = self._build(media_type="audio", format_ids=["140"], use_cookies=False)
        self.assertNotIn("--cookies-from-browser", r["argv"])
        self.assertNotIn("--merge-output-format", r["argv"])

    def test_unknown_format_rejected(self):
        with self.assertRaises(CommandError):
            self._build(format_ids=["9999"])

    def test_invalid_selection_rejected(self):
        with self.assertRaises(CommandError):
            self._build(media_type="audio", format_ids=["137"])

    def test_parse_argv(self):
        argv = build_parse_argv("https://example.com/v", True, "Default")
        self.assertEqual(argv[0], "yt-dlp")
        self.assertIn("--dump-single-json", argv)
        self.assertIn("--no-playlist", argv)
        self.assertEqual(argv[-1], "https://example.com/v")
        self.assertEqual(argv[argv.index("--cookies-from-browser") + 1], "chrome:Default")


class TestDirectories(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.allowed = self.root / "allowed"
        self.allowed.mkdir()
        self.addCleanup(self.tmp.cleanup)

    def test_within_root(self):
        self.assertTrue(is_within(self.allowed / "sub", [self.allowed]))
        self.assertFalse(is_within(self.root / "elsewhere", [self.allowed]))

    def test_check_output_dir(self):
        r = check_output_dir(str(self.allowed), [self.allowed])
        self.assertTrue(r["ok"])
        r2 = check_output_dir(str(self.root / "missing"), [self.allowed])
        self.assertFalse(r2["ok"])
        self.assertIn("不存在", r2["reason"])

    def test_escape_via_symlink_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.allowed / "link"
        link.symlink_to(outside, target_is_directory=True)
        self.assertFalse(is_within(link, [self.allowed]))
        r = check_output_dir(str(link), [self.allowed], allow_any=False)
        self.assertFalse(r["ok"])

    def test_create_subdir(self):
        r = create_subdir(str(self.allowed), "新建", [self.allowed])
        self.assertTrue(Path(r["path"]).is_dir())
        with self.assertRaises(DirError):
            create_subdir(str(self.allowed), "../escape", [self.allowed])

    def test_forbidden_roots(self):
        with self.assertRaises(DirError):
            validate_root_candidate("/")
        with self.assertRaises(DirError):
            validate_root_candidate(str(Path.home()))

    def test_saved_roots_fallback(self):
        self.assertEqual(resolve_allowed_roots(""), CONFIG.allowed_roots)


class TestPersistence(unittest.TestCase):
    def test_sqlite_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "settings.db"
            fake_config = replace(CONFIG, db_backend="sqlite", db_path=db_path)
            with mock.patch("app.db.CONFIG", fake_config):
                from app.db import SettingsStore

                store = SettingsStore()
                store.update({"audio_dir": "/tmp/fake audio", "cookies_default": "1"})
                again = SettingsStore().get_all()
                self.assertEqual(again["audio_dir"], "/tmp/fake audio")
                self.assertEqual(again["cookies_default"], "1")
                self.assertEqual(again["chrome_profile"], "")
                # 只持久化设置项，绝不落盘 Cookie / 原始解析 JSON
                self.assertEqual(set(again), {
                    "audio_dir", "video_dir", "filename_rule", "cookies_default",
                    "chrome_profile", "allowed_roots",
                })


class TestCodeReview(unittest.TestCase):
    """静态 CR：确保没有启用 shell 执行 / 系统命令 / 动态执行 / 敏感字段外泄。"""

    def test_no_shell_true(self):
        for path in sorted((PROJECT_ROOT / "app").glob("*.py")):
            src = path.read_text(encoding="utf-8")
            # 拼接构造，避免静态审查工具把测试断言本身误报为危险写法
            forbidden = [
                "shell" + "=True", "os.system" + "(", "eval" + "(", "exec" + "(",
                "subprocess.getoutput", "subprocess.check_output" + "(",
            ]
            for bad in forbidden:
                self.assertNotIn(bad, src, f"{path.name} 含禁止写法：{bad}")

    def test_subprocess_uses_shell_false(self):
        src = (PROJECT_ROOT / "app" / "ytdlp.py").read_text(encoding="utf-8")
        self.assertIn("shell=False", src)
        self.assertIn("subprocess.Popen", src)

    def test_no_sensitive_fields_in_whitelists(self):
        src = (PROJECT_ROOT / "app" / "ytdlp.py").read_text(encoding="utf-8")
        meta = re.search(r"_META_KEYS = \{.*?\}", src, re.S)
        formats = re.search(r"_FORMAT_KEYS = \{.*?\}", src, re.S)
        self.assertIsNotNone(meta)
        self.assertIsNotNone(formats)
        block = meta.group(0) + formats.group(0)
        for key in ['"url"', '"http_headers"', '"cookies"', '"fragments"',
                    '"manifest_url"', '"requested_formats"', '"thumbnail"']:
            self.assertNotIn(key, block, f"白名单泄漏敏感字段：{key}")

    def test_no_hardcoded_absolute_user_path(self):
        for path in list((PROJECT_ROOT / "app").glob("*.py")) + [PROJECT_ROOT / "tests" / "test_core.py"]:
            src = path.read_text(encoding="utf-8")
            self.assertNotRegex(src, r"/Users/[A-Za-z0-9_.-]+/")
            self.assertNotRegex(src, r"/home/[A-Za-z0-9_.-]+/")

    def test_frontend_never_executes_download(self):
        src = (PROJECT_ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("new Worker(", src)
        self.assertNotRegex(src, r"yt-dlp\s+-f")


if __name__ == "__main__":
    unittest.main(verbosity=2)
