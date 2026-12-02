# 变更记录

## v1.0.3 — 2026-12-02

按用户反馈精简侧栏、把输出目录改成只能通过文件夹选择。

- 移除「允许根目录」编辑区（textarea + 恢复默认按钮）：该配置改由 `.env` 的 `YTDLP_ALLOWED_ROOTS` 在服务端启动时读取。后端 `/api/settings` 仍是部分更新，不提交该字段时不会覆盖已保存值，已有配置不受影响。
- 移除「安全边界说明」侧栏卡片及其渲染逻辑；`bootstrap` 仍返回 `security_notes`，前端不再使用。路径安全提示保留在第 3 步的「关于本机路径」与 README 第 6、7 节。
- 「音频输出目录」「视频输出目录」改为 `readonly` 只读展示 + 「浏览…」按钮，点击输入框或按钮都打开服务端目录浏览弹窗；路径只能来自 `/api/dirs` 返回的允许根内目录，不再支持手工输入，避免伪造绝对路径。选择后由「保存设置」统一持久化并提示。
- 目录浏览弹窗新增 `state.modalTarget`（`output` / `audio` / `video`），按目标字段回填路径；主流程第 3 步的「浏览…」行为不变。
- `app.js` 同步清理 `allowedRoots` / `securityNotes` / `roots-default` 的所有引用；新增 `setDirInput()` 把完整路径写进只读框 `title`（长路径可悬停查看）；CSS 去掉无用 `.notes-card` 规则、新增 readonly 输入框样式，并给 `.dir-row .btn` 加 `flex: none` 防止「浏览…」按钮被压扁裁字。
- 静态资源版本号 bump 到 `?v=1.0.3`（改了 HTML 与 JS，必须绕过浏览器缓存）；应用版本 1.0.3。README / CHANGELOG 同步。

## v1.0.2 — 2026-12-02

重新设计页面布局，解决原来 6 张卡片纵向平铺、流程与辅助设置混杂导致的混乱。**纯前端布局改动，不改任何业务逻辑、接口与 JS 交互代码**。

- `static/index.html`：改为「顶部流程导览 + 左侧主工作区（1→4 步）+ 右侧辅助侧栏」结构；「本机设置」「安全边界说明」从流程中移出到侧栏；新增纯展示的流程导览与初始引导卡。所有 DOM id、`data-action`、tab / 格式选择器等 JS 依赖钩子原样保留。
- `static/styles.css`：新增双栏 grid、流程导览、卡片头分隔线、初始引导卡样式；侧栏桌面宽度下 sticky；补 1080 / 860 / 520 三档响应式断点与 `min-width: 0` 等防溢出处理；命令框加左侧强调边框。
- 初始引导卡用 CSS `:has(#resultCard:not(.hidden))` 在解析成功后自动隐藏，零 JS 改动；旧浏览器不支持时最多是多显示一张提示卡，不影响功能。
- `README.md` 补充界面布局说明；版本号同步为 1.0.2。
- 验收：36 项单元测试全过；无头 Chrome 在 1440 / 768 / 500px 及「解析完成后」四种状态截图确认无溢出、无重叠；实测 `documentElement.scrollWidth == innerWidth`。接口回归正常（含 CSRF / Host 拒绝）。
- 修复「新 HTML + 旧 CSS」缓存问题：静态资源响应原本无 `Cache-Control`，浏览器会启发式强缓存旧副本，导致改动后页面样式错乱（新增元素无样式、`<ol>` 出现默认编号）。现给 `styles.css` / `app.js` 引用加 `?v=1.0.2` 版本号强制刷新 URL；**以后每次改前端都要同步 bump 这个版本号**。不改后端，静态文件仍实时读盘，无需重启服务。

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
