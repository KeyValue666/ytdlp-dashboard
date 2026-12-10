# yt-dlp Dashboard

在 macOS 本机运行的网页工具：粘贴视频网址 → 调用本机 `yt-dlp` 解析元数据和真实可用格式 → 选媒体类型、格式、目录、文件名 → 生成一条可复制到 zsh 终端执行的命令。

**应用只解析和生成命令，绝不在后台下载文件、绝不执行生成的命令。**

---

## 1. 功能

- 强制单视频解析：`--dump-single-json --skip-download --no-playlist`
- 展示来源网站、标题、上传者、视频 ID、时长、发布日期、是否播放列表
- 按 yt-dlp 实际结果列出纯音频流 / 纯视频流 / 已含音视频的合并格式，按清晰度与码率排序并标注「最高可用」
- 每个格式显示 format ID、容器、音视频编码、分辨率、帧率、音频码率 / 采样率 / 声道、HDR、文件大小（区分「估算」与「未知」，不编造）
- 三种模式：仅音频 / 视频加音频（单文件或视频流 + 音频流合并）/ 仅视频（仅在该类格式真实存在时可选）
- 合并容器按实际编码决定：MP4 兼容组合优先 MP4，否则 MKV；不兼容时拒绝强制指定 MP4/WebM
- 音频与视频目录分别设置并持久化；目录浏览限制在允许根路径内，做规范化、存在性、可写性、symlink 逃逸检查
- 文件名可编辑，默认用清理后的标题；「推测曲名」按「曲名 - 艺人」结构保守切分，不确定就用完整标题，不编造
- 可选 Chrome Cookie（`--cookies-from-browser chrome[:PROFILE]`），Cookie 只由本机 yt-dlp 读取
- 生成完整 zsh 命令，一键复制并提示「命令已复制」
- 显示 yt-dlp / FFmpeg / FFprobe 版本与检查结果

---

## 2. 目录结构

```
ytdlp-dashboard/
├── AGENTS.md                 # 需求说明
├── README.md                 # 本文档
├── CHANGELOG.md              # 变更点
├── .gitignore                # 忽略本机数据 / venv / .env / .workbuddy
├── .env.example              # 配置示例（复制为 .env）
├── run.py                    # PyCharm / IDE 一键运行入口
├── requirements.txt          # 核心依赖
├── requirements-dev.txt      # 测试依赖（httpx，仅开发/CI 需要）
├── requirements-mysql.txt    # 可选 MySQL 8 依赖
├── app/
│   ├── __init__.py
│   ├── __main__.py           # 启动入口：python3 -m app
│   ├── config.py             # 配置（强制回环绑定、允许根、限制项）
│   ├── logging.py            # 结构化日志：脱敏、请求 ID、级别与落盘轮转
│   ├── db.py                 # SQLite / 可选 MySQL 设置持久化
│   ├── models.py             # 请求体校验（Pydantic）
│   ├── security.py           # CSRF / Host / Origin / 限流 / 输入校验 / 错误脱敏
│   ├── files.py              # 目录校验与浏览、文件名清理与曲名推测
│   ├── ytdlp.py              # yt-dlp 参数数组调用、格式白名单化、内存缓存
│   ├── command.py            # 容器决策 + shlex 安全转义的命令生成
│   ├── api.py                # /api/* 路由
│   ├── state.py              # 设置存储单例
│   └── main.py               # FastAPI 装配
├── static/
│   ├── index.html            # 页面骨架（Bootstrap 结构）
│   ├── styles.css            # 样式（含窄屏适配与 Bootstrap 变量覆盖）
│   ├── app.js                # 原生 JS 交互（Bootstrap 组件 + 业务逻辑）
│   └── vendor/               # 本地 Bootstrap 5.3.3，离线可用、无构建链
│       ├── bootstrap.min.css
│       └── bootstrap.bundle.min.js
├── scripts/start.sh          # 本机启动脚本
├── tests/
│   ├── test_core.py          # 纯函数离线自检（40 项）
│   ├── test_api.py           # 接口层 TestClient + DNS 校验（19 项）
│   ├── test_logging.py       # 日志脱敏与埋点（18 项）
│   └── test_frontend_contract.py  # 前端 DOM / 接口契约（8 项）
└── data/                     # 运行时生成，已忽略，不入库
    └── settings.db           # SQLite 数据库
```

---

## 3. 环境要求

- macOS + Python 3.9+ + zsh
- 本机已安装 `yt-dlp`、`FFmpeg`、`FFprobe`（用命令行调用，不作为 Python 库）
  - 检查：`yt-dlp --version && ffmpeg -version && ffprobe -version`
  - 安装：`brew install yt-dlp ffmpeg`（或 `pip install -U yt-dlp`）

---

## 4. 安装与启动

```bash
cd <项目目录>

python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt

# 推荐：只绑定 127.0.0.1，关闭访问日志，避免本机路径写进日志
./scripts/start.sh
# 等价于：
./.venv/bin/python -m app

# 也可显式指定回环地址（只允许 127.0.0.1 / localhost）
./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

打开 `http://127.0.0.1:8765`。端口由 `YTDLP_PORT` 控制，Host 在代码里被强制为回环地址，即使 `.env` 里写了公网地址也会被纠正。

### 在 PyCharm 中启动（macOS）

**1. 选对解释器**（否则报 `ModuleNotFoundError: No module named 'fastapi'`）

`PyCharm → Settings → Project: ytdlp-dashboard → Python Interpreter → Add Interpreter → Add Local Interpreter → Virtualenv Environment → Existing`，Interpreter 选 `<项目目录>/.venv/bin/python`。PyCharm 通常会自动识别 `.venv`，在右下角解释器选择器里直接选它即可。

**2. 运行（推荐：右键一键）**

打开项目根目录的 `run.py`，右键 → `Run 'run'`。或 `Run → Edit Configurations → + → Python`：

- Script path：`<项目目录>/run.py`
- Working directory：项目根目录
- Python interpreter：上一步的 `.venv`

`run.py` 等价 `python -m app`，并会按需把 Homebrew 的 bin 目录补进进程 PATH —— 从 Dock 启动的 PyCharm 不继承 shell 的 PATH，否则会出现「yt-dlp 未检测到」。

**3. 不新增文件也能跑**

`Run → Edit Configurations → + → Python`，把 `Script path` 下拉切换为 **Module name**，填 `app`；Working directory = 项目根目录；解释器 = `.venv`。这条走 `app/__main__.py`，同样会自动补 PATH。

> 别用 PyCharm 自动生成的 `FastAPI` 运行配置，它可能覆盖 host 等参数。用普通 Python 配置，host 由代码强制为 `127.0.0.1`。

**4. 打开浏览器**：`http://127.0.0.1:8765`。

| 现象 | 处理 |
| --- | --- |
| `No module named 'fastapi'` | 解释器没选 `.venv` |
| `No module named 'app'` | Working directory 不是项目根；或右键项目根 → `Mark Directory as → Sources Root` |
| 页面能开但提示 `yt-dlp 未检测到` | 运行配置的 Environment variables 加 `PATH=/opt/homebrew/bin:/usr/local/bin:$PATH`；或分别设 `YTDLP_BIN`、`FFMPEG_BIN`、`FFPROBE_BIN` 为绝对路径（只放运行配置里，别写进会被 git 跟踪的文件） |
| 端口被占用 | 在 `.env` 或运行配置里设 `YTDLP_PORT=8766`，允许的 Host / Origin 会自动跟着变 |
| 浏览器打不开 | 只访问 `127.0.0.1:8765`，不要改 host |

MySQL 8 可选后端：

```bash
./.venv/bin/pip install -r requirements-mysql.txt
cp .env.example .env
# 编辑 .env：YTDLP_DB_BACKEND=mysql 及 YTDLP_MYSQL_* 配置
```

---

## 5. 配置与数据库

复制 `.env.example` 为 `.env`（`.env` 已被 `.gitignore` 忽略）：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YTDLP_HOST` | `127.0.0.1` | 只允许 `127.0.0.1` / `localhost` / `::1` |
| `YTDLP_PORT` | `8765` | 本机端口 |
| `YTDLP_DB_BACKEND` | `sqlite` | `sqlite` 或 `mysql` |
| `YTDLP_DB_PATH` | `data/settings.db` | SQLite 文件位置 |
| `YTDLP_MYSQL_*` | — | 可选 MySQL 8 连接参数 |
| `YTDLP_ALLOWED_ROOTS` | `~/Downloads:~/Movies:~/Music:~/Documents/ytdlp-dashboard` | 允许根目录，用 `:` 分隔 |
| `YTDLP_ALLOW_ANY_OUTPUT_DIR` | `0` | 设为 `1` 才允许输出目录落在白名单外（不推荐） |
| `YTDLP_PARSE_TIMEOUT` | `60` | 单次解析超时秒数 |
| `YTDLP_MAX_OUTPUT_BYTES` | `8388608` | yt-dlp 输出上限，超限立即终止进程 |
| `YTDLP_RATE_LIMIT` / `YTDLP_RATE_WINDOW` | `12` / `60` | 每 60 秒最多 12 次解析 |
| `YTDLP_MIN_VERSION` | `2024.01.01` | 低于此版本给出警告 |
| `YTDLP_PARSE_CACHE_TTL` / `YTDLP_PARSE_CACHE_CAPACITY` | `1800` / `20` | 解析结果的进程内缓存时长（秒）与最多条数 |
| `YTDLP_TOOLS_CACHE_TTL` | `300` | yt-dlp / FFmpeg / FFprobe 版本探测结果缓存时长（秒） |
| `YTDLP_LOG_LEVEL` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `YTDLP_LOG_FILE` | 空 | 留空只打印到终端；填路径才额外落盘（轮转） |
| `YTDLP_LOG_MAX_BYTES` / `YTDLP_LOG_BACKUPS` | `2097152` / `3` | 单个日志文件上限与保留个数 |

**SQLite 是默认数据库**，首次启动自动建表，只保存用户设置：音频输出目录、视频输出目录、最近使用的文件名规则、Chrome Cookie 默认勾选状态、Chrome profile 名称、允许的目录根路径。不保存 Cookie、不保存 yt-dlp 原始 JSON、不保存解析结果、不保存下载历史。

设置库带 `schema_version` 表与幂等迁移框架（SQLite / MySQL 各一套）：启动时自动把结构升到当前版本，已有设置原样保留；后续新增表只需追加一条迁移函数。

允许根目录由 `.env` 的 `YTDLP_ALLOWED_ROOTS` 在服务端启动时配置，不在页面上编辑；服务端会拒绝系统目录、用户主目录本身、隐藏目录等敏感路径。页面「本机设置」只配置音频 / 视频输出目录、文件名规则与 Cookie 开关。数据库文件与所有运行数据都在 `.gitignore` 内，**不会进入 git**。

### 运行日志

默认只打印到启动服务的终端（stderr），不落盘。每行格式为
`时间 级别 [请求ID] 模块 事件 字段=值`，同一个请求的日志共享同一个请求 ID，响应头 `X-Request-Id` 里也有，方便对照。

```
21:37:49.475 INFO  [25313a96e749] ytdlp.api        parse.start url=https://www.youtube.com/<路径与查询串已隐藏，含query> cookies=False
21:37:49.527 DEBUG [25313a96e749] ytdlp.security   validate.dns_ok host=www.youtube.com addrs=1
21:37:49.529 DEBUG [25313a96e749] ytdlp.ytdlp      exec.spawned pid=39661 bin=/opt/homebrew/bin/yt-dlp
21:37:49.980 WARNING [25313a96e749] ytdlp.ytdlp    exec.end bin=yt-dlp rc=1 stdout_bytes=5 stderr_bytes=1650 ms=452.5
21:37:49.981 WARNING [25313a96e749] ytdlp.ytdlp    parse.classified code=NETWORK_ERROR rc=1 stderr_len=1650 detail_len=611
21:37:49.981 WARNING [25313a96e749] ytdlp.security http.request method=POST path=/api/parse status=400 ms=506.5
```

**INFO（默认）覆盖的关键节点**：启动摘要（版本 / 端口 / Python / 数据库 / schema 版本 / 允许根数量 / 限流参数）、数据库连接与每条迁移、每个工具探测结果、每个请求（方法 / 路径 / 状态码 / 耗时）、解析全过程（URL 主机、Cookie 开关、格式数量、缓存写入）、每次 yt-dlp / FFmpeg 子进程结束（退出码 / 输出字节数 / 耗时）、命令生成结果（格式组合、容器、输出模板、命令长度）、目录校验与创建、所有安全拒绝（Host / Origin / Referer / 跨站 / CSRF / 限流 / SSRF / DNS 内网）、所有接口错误码。

**DEBUG 追加**：完整 argv（URL 已脱敏）、DNS 解析细节、格式归一化数量、容器判定依据、缓存命中与淘汰、默认目录创建明细。

**日志里永远不会出现的**：URL 的路径与查询串（常含签名）、CSRF token 值、Cookie 内容、授权头、数据库密码、yt-dlp 原始 stderr 文本。脱敏在写入 handler 之前完成，文件与终端一致；落盘时还有一层兜底过滤器再扫一遍。

---

## 6. Cookie 的本机安全边界与失败处理

- 复选框默认关闭。勾选后，解析命令和最终生成的命令都带 `--cookies-from-browser chrome`；填写 profile 时用 `chrome:PROFILE`（作为单个 argv 元素，profile 名称走字符白名单校验）。
- Cookie **只由本机 yt-dlp 从本机 Chrome 读取**。应用不读取、不导出、不保存、不记录、不上传、不在页面或日志中显示 Cookie 内容；数据库只存「是否默认勾选」这个布尔值。
- 服务只绑定 `127.0.0.1`；第三方站点请求会被 Host / Origin / `Sec-Fetch-Site` / CORS / CSRF 多层拒绝。
- Chrome Cookie 数据库被锁定或解密失败时，返回明确建议（退出 Chrome 后重试、填写正确的 profile），**不自动重试、不打印认证数据**；错误文本经过脱敏。
- **macOS 上最常见的失败原因是「完全磁盘访问权限」**：打开 系统设置 → 隐私与安全性 → 完全磁盘访问权限，把启动本服务的终端或 PyCharm 加入并勾选，然后完全退出并重开该程序。缺这个权限时 yt-dlp 会报 `could not find chrome cookies database`（其实是没权限，不是文件不存在），界面会据此提示，不会误导为「视频没有可用格式」。
- **B 站会员音质（30250 杜比 / 30251 Hi-Res）必须带会员 Cookie 才会下发**。未登录时接口只返回 30216 / 30232 / 30280 三档 AAC，页面上不会有更高档位可选——这是接口行为，不是 UI 过滤。带上 Cookie 后必须**重新解析**才会出现新增格式。
- 会员 / 登录受限判断只来自 yt-dlp 的实际报错或元数据 `availability` 字段，界面会标明判断依据，不靠预设猜测。

---

## 7. 安全设计（自检清单）

| 项 | 实现 |
| --- | --- |
| 绑定地址 | 代码强制回环地址（127.0.0.1 / localhost / ::1），不接受任何公网地址 |
| subprocess | 参数数组 + `shell=False` + `stdin=DEVNULL`；全项目无 `shell=True` / `os.system` / `eval` / `exec` |
| URL 校验 | 仅 http/https；拒绝凭据、控制字符、本机 / 内网 / `.local` 地址（SSRF 防护） |
| 输出限制 | 解析超时、`os.read` 分块累计、超 8MB 立即 `kill`；同一时刻只允许 1 个 yt-dlp 进程 |
| 防滥用 | 解析限流（12 次/60 秒）+ 其它写操作限流；无自动重试 |
| 请求来源 | Host 白名单、Origin / Referer 白名单、`Sec-Fetch-Site` 拒绝跨站、CORS 仅本机来源 |
| CSRF | 进程内随机 token，所有 POST 必须带 `X-CSRF-Token`，使用常量时间比较 |
| 数据外泄 | yt-dlp 返回字段走严格白名单；`url` / `http_headers` / `cookies` / `fragments` / 签名参数一律不出后端 |
| 错误脱敏 | 隐藏 URL 路径与查询串、Cookie / 认证头、Cookie 数据库细节，并截断长度；对外只展示后端固定的中文摘要，脱敏原文放 `detail` 字段供折叠查看 |
| 响应头 | CSP（`default-src 'self'`，禁止内联脚本 / 外链资源）、`X-Frame-Options: DENY`、`nosniff`、`Referrer-Policy` |
| DNS 校验 | URL 先做字面 IP 校验，再解析域名；命中 loopback / private / link-local 直接拒绝（防 DNS rebinding 绕过） |
| 命令自检 | 生成后用 `shlex.split` 反解并与 argv 逐项比对，不一致直接拒绝返回 |
| 日志 | 关闭 uvicorn access log；只记录脱敏摘要，不记录完整 stderr / URL / 本机路径 |
| 目录安全 | `realpath` 规范化、存在性 / 可写性检查、允许根白名单、拒绝隐藏目录与 symlink 逃逸、只列目录名 |
| 命令生成 | 所有 argv 元素经 `shlex.quote`；格式 ID 必须命中本次解析缓存白名单；URL 取自服务端已校验缓存 |
| 命令执行 | 生成的命令只作为字符串返回，网页与后端都不执行下载 |
| 持久化 | 仅用户设置落盘；解析结果只存在进程内带 TTL 的缓存，重启即失效 |

生成命令固定包含：`yt-dlp`、必要时 `--cookies-from-browser chrome[:PROFILE]`、`-f <选择器>`、`-P <目录>`、`-o <模板>`、必要时 `--merge-output-format`、`--no-overwrites`、`--no-playlist`、原始 URL。冲突保护默认在输出模板附加 `[%(id)s]`（yt-dlp 模板变量，不是 shell 变量），用户文件名中的 `%` 会转义为 `%%`。

---

## 8. 使用流程

界面是单页工作台：顶栏放 `yt-dlp` / FFmpeg / FFprobe 检查结果与「设置」入口；主工作区按「1 解析 → 2 选格式 → 3 输出设置 → 4 生成命令」四步纵向展开，解析成功后自动点亮；右侧 sticky 摘要栏实时显示当前选择并承载「生成命令」，窄屏（<1120px）收为底部可展开操作条。「本机设置」是独立抽屉，不占流程空间。初始未解析时显示一条紧凑的步骤带。安全边界说明见第 6、7 节与第 3 步的路径提示。

1. 顶部确认 `yt-dlp` / FFmpeg / FFprobe 检查结果。
2. 粘贴网址 → 勾选（或不勾选）Chrome Cookie → 点「开始解析」。
3. 查看视频摘要；在「视频 + 音频 / 仅音频 / 仅视频」中切换，选择格式或一组视频流 + 音频流。格式区可切换排序（yt-dlp 顺序、清晰度码率、格式 ID）并输入关键词筛选，二者只影响显示，不改变默认选择和最终命令；筛选时始终保留当前选中项。
4. 在「输出设置」确认目录（可手动输入绝对路径，或点「浏览」在允许根内选择 / 新建文件夹）、编辑文件名、选择扩展名策略。目录校验通过后自动持久化。
5. 点「生成命令」→ 查看命令与容器判定依据 → 点「复制命令」（提示「命令已复制」）→ 粘贴到 macOS zsh 终端手动执行。生成后若改动格式、目录、文件名、容器策略、防覆盖或 Cookie 选项，命令会被标记为过期并禁用复制，需重新生成后再复制。
6. 「本机设置」抽屉里点「浏览…」为本机文件夹选择音频 / 视频输出目录（只读展示，不支持手动输入路径），再点「保存设置」持久化；同时可保存文件名规则、Cookie 默认状态与 profile。允许根目录由 `.env` 配置。

未选格式、目录无效、文件名为空时「生成命令」按钮禁用。静态资源由服务端统一返回 `Cache-Control: no-cache` 并用 ETag 回源校验（未修改时返回 304），改动前端后普通刷新即可生效，**不再需要手工维护 `?v=` 版本号**。应用版本统一由 `app/__init__.py::__version__` 提供，页脚显示当前版本。

**前端框架与快捷键**：页面使用本地化 Bootstrap 5.3.3（CSS / JS 均在 `static/vendor/`，不走 CDN、不需要 Node 构建链），设置抽屉是 Offcanvas、目录浏览是 Modal、轻提示是 Toast；`static/styles.css` 只覆盖 `--bs-*` 变量做 macOS 浅色皮肤。Escape 与点击遮罩关闭由组件处理，Offcanvas 另有一小段 Tab 焦点循环补丁。快捷键：`⌘/Ctrl + Enter` 解析、`/` 聚焦格式筛选（输入框内不拦截，可正常输入 `/`）、`⌘/Ctrl + Shift + C` 复制命令；抽屉或弹窗打开时全局快捷键让位。

---

## 9. 手动验收步骤

1. **解析公开视频**：输入一个公开视频网址，点「解析」，确认标题、上传者、时长、格式列表出现，且播放列表链接只解析出单个视频。
2. **切换音频 / 视频格式**：在三个分类 tab 间切换，确认只有 yt-dlp 实际返回的格式出现；换选不同清晰度 / 码率，确认「最高可用」「估算」「未知」「需要登录 / 可能需要会员」标记正确。
3. **填写目录与文件名**：点「浏览」进入允许根内的子目录并新建文件夹；确认越界路径被拒绝；手动改文件名，用「使用完整标题 / 使用推测曲名」切换。
4. **切换 Cookie 选项**：勾选 Chrome Cookie 并填 profile，重新解析，确认生成命令里出现 `--cookies-from-browser chrome:PROFILE`；取消勾选后消失。
5. **复制命令**：生成命令后点复制，确认提示「命令已复制」；把命令贴到 zsh 里检查引号转义（含空格、`&`、单引号、`%` 的路径 / 文件名 / URL 都不能被 shell 拆开）。
6. **重启后检查设置持久化**：保存设置 → 停掉服务 → 重新 `./scripts/start.sh` → 刷新页面，确认音频 / 视频目录、文件名规则、Cookie 默认状态、profile、允许根目录都还在。
7. **异常与重试**：输入无效 URL、不可写目录、超时站点，确认有清晰错误信息、重试入口，且错误文本不含完整带签名的 URL、Cookie 或认证头。
8. **离线自检**：`./.venv/bin/pip install -r requirements-dev.txt` → `./.venv/bin/python -m unittest discover -s tests -v`（85 项：纯函数 40、接口层 19、日志 18、前端契约 8）。接口层使用 `TestClient` + 内存假存储，不读写真实 SQLite，也不会调用真实 yt-dlp。

9. **UI 组件与快捷键**：点「设置」确认抽屉打开、Escape 关闭且焦点不会跑到背景；从抽屉点「浏览…」确认目录弹窗在上层、Escape 只关弹窗；确认 ⌘/Ctrl+Enter 解析、`/` 聚焦筛选、⌘/Ctrl+Shift+C 复制命令生效，输入框内按 `/` 仍可输入字符。
10. **离线资源**：断网刷新页面，确认样式、抽屉、弹窗与提示仍正常，页面没有引用任何外部 CDN。

---

## 10. 自检与代码审查

```bash
./.venv/bin/pip install -r requirements-dev.txt   # 首次跑测试需要 httpx
./.venv/bin/python -m compileall -q app
./.venv/bin/python -m unittest discover -s tests -v
```

`tests/test_core.py` 中的静态审查会检查：全项目没有 `shell=True`、`os.system`、`eval`、`exec`；`ytdlp.py` 使用 `subprocess.Popen(..., shell=False)`；响应字段白名单不含敏感键；源码和测试中没有硬编码的真实用户绝对路径；前端不执行下载命令。`tests/test_frontend_contract.py` 校验 app.js 引用的 DOM id 全部存在、前端调用的接口都能在后端路由中找到、页面不引用任何外部 CDN。

---

## 11. 注意事项

- 应用不下载文件，也不保证目标站点可访问；解析能力取决于本机 `yt-dlp` 版本与网络。
- 浏览器不会暴露本机真实路径，目录浏览由本机服务端在白名单内完成；若需要放到外接磁盘，在 `.env` 的 `YTDLP_ALLOWED_ROOTS` 中显式添加该目录。
- 站点返回的格式、大小、可用性完全由 yt-dlp 决定：大小可能是「估算」或「未知」，应用不会补算或编造。
- 本项目由 git 跟踪，`.env`、`data/`、`.venv/`、`.workbuddy/` 等含本机信息的内容均已忽略；提交前请确认没有把真实路径或凭据写进会被跟踪的文件。
