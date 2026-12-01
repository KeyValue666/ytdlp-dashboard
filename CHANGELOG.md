# 变更记录

## v1.0.1 — 2026-12-01

补充 PyCharm / IDE 启动支持。

- 新增根目录 `run.py`：右键 `Run 'run'` 即可启动，等价 `python -m app`。
- 新增 `app/config.py::ensure_cli_on_path()`：仅当找不到 `yt-dlp` 时，把 `/opt/homebrew/bin`、`/usr/local/bin` 前置追加到进程 PATH，解决从 Dock 启动的 PyCharm 不继承 shell PATH 导致工具检测失败的问题；不覆盖原有 PATH、不改系统设置。`app/__main__.py` 与 `run.py` 都调用它。
- `README.md` 新增「在 PyCharm 中启动」章节（解释器选择、两种运行配置、常见报错排查）。
- 版本号同步为 1.0.1。

## v1.0.0 — 2026-12-01

首次完整实现，按 `AGENTS.md` 需求交付可运行的本机 yt-dlp 网页工具。

### 新增：后端

- `app/config.py`：集中配置，强制回环绑定、允许根目录、解析超时 / 输出上限 / 限流、最低 yt-dlp 版本；无硬编码本机绝对路径。
- `app/db.py`：SQLite 默认 + MySQL 8 可选的设置持久化，参数化 SQL，只保存用户设置。
- `app/security.py`：CSRF token、Host / Origin / Referer / `Sec-Fetch-Site` 校验中间件、滑动窗口限流、URL / profile / format ID 白名单校验、错误脱敏。
- `app/files.py`：目录规范化 / 存在性 / 可写性 / 白名单 / symlink 逃逸检查，受限目录浏览与新建文件夹，文件名清理、保守曲名推测、yt-dlp 模板 `%` 转义。
- `app/ytdlp.py`：参数数组 + `shell=False` + 超时 + 输出大小上限的 yt-dlp 调用；格式严格白名单化（大小区分精确 / 估算 / 未知）；会员限制依据实际报错与 `availability`；带 TTL 的进程内解析缓存（不落盘）。
- `app/command.py`：按实际编码判定 MP4 / MKV / WebM 容器，拒绝强制不兼容扩展名；`shlex.quote` 生成完整 zsh 命令，只生成不执行。
- `app/api.py`、`app/main.py`、`app/state.py`、`app/__main__.py`：本机 API、CORS + 安全中间件装配、关闭 access log 的启动入口。

### 新增：前端

- `static/index.html` / `styles.css` / `app.js`：现代化中文单页界面，四步流程（解析 → 选格式 → 输出设置 → 生成命令）、三种媒体分类、加载 / 超时 / 错误 / 重试状态、目录浏览弹窗、设置持久化、命令复制提示、窄屏适配。所有动态内容插入 DOM 前做 HTML 转义。

### 新增：工程与文档

- `.gitignore`、`requirements.txt`、`requirements-mysql.txt`、`.env.example`、`scripts/start.sh`。
- `README.md`：安装启动、配置、数据库、Cookie 边界、安全清单、使用流程、手动验收步骤。
- `tests/test_core.py`：36 项离线自检，覆盖输入校验、脱敏、文件名、容器决策、命令转义 roundtrip、目录逃逸、SQLite 持久化、静态代码审查。

### 自检结果

- `python -m compileall -q app` 通过。
- 36 项单元测试全部通过。
- 静态审查通过：无 `shell=True` / `os.system` / `eval` / `exec`，响应白名单不含敏感字段，源码与测试无硬编码真实用户绝对路径。
- 审查中发现并修复：`ValidationError` 继承 `ValueError`，IP / 内网地址校验里的异常被自身 `except ValueError` 吞掉，导致本机与内网 URL 未被拒绝；已改为先解析再判断的结构，并补了回归测试。

### 接口自检中发现并修复

- `/api/check-dir` 等接口 500：`_current_roots()` 之前返回字符串元组，而目录函数期望 `Path`；改为直接返回 `resolve_allowed_roots()` 的 `Path` 元组，重启后接口正常。
- macOS TCC 隐私权限会拒绝列出「下载」目录内容：目录浏览改为返回空列表 + 明确授权建议（而不是 400），用户仍可选择当前目录或手动输入绝对路径。
- 真实解析公开视频时本机代理不可用，59 秒后按预期返回 `NETWORK_ERROR`，错误文本已脱敏（不含带签名 URL、Cookie、认证头）。用注入 yt-dlp 输出的方式补做端到端自检：解析规范化 → 缓存 → 命令生成 → `shlex` roundtrip 全部通过，敏感字段未出现在响应中。
- 补充 `.gitignore`：忽略 `.idea/` / `.vscode/` 等 IDE 本地配置（可能含本机绝对路径）。

- 仅做本地 git commit，不执行 push。
