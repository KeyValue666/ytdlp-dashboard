"""前端契约静态检查：纯文本解析，不需要浏览器或 Node。

保护两类容易在重构中悄悄断掉的东西：
1. 后端接口路径与前端调用必须对得上；
2. app.js 引用的 DOM id 必须真实存在（含运行期生成的 id）。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
API = (ROOT / "app" / "api.py").read_text(encoding="utf-8")

_ID_RE = re.compile(r'id="([A-Za-z0-9_-]+)"')
_JS_GET_RE = re.compile(r"\$\('([A-Za-z0-9_-]+)'\)")
_API_CALL_RE = re.compile(r"api\('(/api/[^']+)'")


class TestFrontendContract(unittest.TestCase):
    def test_static_assets_not_versioned(self) -> None:
        # 缓存由服务端 Cache-Control: no-cache 负责，前端不再手工带 ?v=
        self.assertNotRegex(HTML, r'/static/(?:styles\.css|app\.js)\?v=')

    def test_no_duplicate_ids(self) -> None:
        ids = _ID_RE.findall(HTML)
        self.assertEqual(len(ids), len(set(ids)), "index.html 存在重复 id")

    def test_js_ids_all_resolve(self) -> None:
        html_ids = set(_ID_RE.findall(HTML))
        runtime_ids = set(_ID_RE.findall(JS))
        referenced = set(_JS_GET_RE.findall(JS))
        missing = referenced - html_ids - runtime_ids
        self.assertEqual(missing, set(), f"app.js 引用了不存在的 id: {sorted(missing)}")

    def test_frontend_api_paths_exist(self) -> None:
        backend = {"/api" + p for p in re.findall(r'@router\.(?:get|post)\("([^"]+)"', API)}
        used = {u.split("?", 1)[0] for u in _API_CALL_RE.findall(JS)}
        self.assertTrue(used, "没有从 app.js 提取到任何接口调用")
        missing = used - backend
        self.assertEqual(missing, set(), f"前端调用了后端不存在的接口: {sorted(missing)}")

    def test_media_type_values(self) -> None:
        for value in ("video_audio", "audio", "video"):
            self.assertIn(f'data-media="{value}"', HTML)

    def test_no_inline_style_attribute(self) -> None:
        # CSP 的 style-src 'self' 不允许 style 属性；JS 的 element.style 属于 CSSOM，不受影响
        self.assertNotRegex(HTML, r'\sstyle="')

    def test_command_written_via_text_content(self) -> None:
        self.assertIn("$('commandText').textContent", JS)
        self.assertNotRegex(JS, r"commandText'\)\.innerHTML")

    def test_no_remote_assets(self) -> None:
        # 页面必须完全离线可用，不允许引用外部 CDN / 字体 / 图片
        self.assertNotRegex(HTML, r'(?:src|href)="https?://')
        self.assertNotRegex(JS, r'https?://[^\s\'"]+\.(?:js|css|woff2?|png|jpg)')


if __name__ == "__main__":
    unittest.main(verbosity=2)
