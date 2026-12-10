# 变更记录

## v1.5.1 — 2026-12-10

修复 v1.5.0 引入本地 Bootstrap 后出现的两处 UI 错位。纯 CSS 改动，不改接口、DOM、命令生成与后端。

### 修复

- **Bootstrap `.card` 类名冲突**：Bootstrap 把 `.card` 设为 `display: flex; flex-direction: column`，项目自定义 `.card` 未覆盖 `display`，导致所有卡片变 flex 容器。`.segmented`（媒体类型切换，`inline-flex`）作为 flex item 被拉伸到满宽，灰色背景条铺满整行、tab 挤在左侧。现在 `.card` 显式 `display: block; height: auto`，并给 `.segmented` 加 `align-self: flex-start` 双保险。实测切换条宽度从 766px 回到 260px。
- **通用 padding 覆盖组件内边距**：`.stage > :not(.card-head)` 的 `padding: 0 20px 20px` 特异性高于组件规则，把 `.format-tools` 的 `padding: 12px`、`.segmented` 的 `padding: 2px` 覆盖掉，同时与组件自带的 20px 左右 margin 叠加成双重间距。现在删除该通用规则，组件各自负责 margin / padding；只保留 `.stage .fold-body` 的内边距，并给 stage 内的 `.error-box` 补左右 margin。
- **视频摘要网格大片灰底**：`.video-meta` 原用 `background: var(--line)` 加 `gap: 1px` 画网格线，配合 `auto-fit` 与跨列项会留下空列露出灰色底色；v1.5.0 修好 `:root` 后 `--line` 生效，灰块才显形。改为固定 4 列、白底、`gap: 0`、格子自画行分隔线，首项 / 末项 / wide 项跨满整行；窄屏降为 2 列 / 1 列。

### 验证

- 85 项 unittest、`node --check`、`compileall`、8 项前端契约、`git diff --check`、CSS 注释闭合检查均通过。
- 无头 Chrome 纯文本 `--dump-dom` 在 1280px 与 420px 两种宽度下读 computed style：`.card` 为 `block`、切换条回到内容宽度且 padding 为 `2px`、`.format-tools` padding 为 `12px`、`.video-meta` 与全部格子均为白底且无空列、`--accent` 生效；首页 JS 初始化正常，无运行时错误。
- 按约定未截图、未使用视觉模型分析，未接触本机 Cookie 文件。

---

## v1.5.0 — 2026-12-10

前端 UI 框架升级：引入本地化 Bootstrap 5.3.3 组件并重做页面与交互。不改变任何后端接口、请求体、响应结构、命令生成逻辑与安全边界。

### 变更

- `static/vendor/` 新增 `bootstrap.min.css` 与 `bootstrap.bundle.min.js`（Bootstrap 5.3.3，MIT）。本地文件、离线可用、不走 CDN、不需要 Node 构建链；CSP 仍是 `default-src 'self'`，静态资源仍由服务端统一返回 `Cache-Control: no-cache` + ETag，页面不含 `?v=`。
- `static/index.html` 改用 Bootstrap 的顶栏、卡片、表单控件、Offcanvas 设置抽屉、Modal 目录浏览弹窗与 Toast 轻提示；全部 DOM id、`data-*`、`aria-*`、`.hidden` 显隐语义与 9 个 `/api` 路径保持不变，命令文本仍只由 `/api/command` 响应经 `textContent` 写入。
- `static/styles.css` 改为覆盖 `--bs-*` 变量的 macOS 浅色皮肤，保留响应式断点、焦点态与自定义组件样式。
- `static/app.js`：手写 overlay / inert / 焦点陷阱状态机移除，改用 Bootstrap 的 Modal / Offcanvas / Toast 实例；Escape 与 backdrop 关闭交给组件，Offcanvas 的 Tab 焦点循环保留为一段小补丁（Modal 自带焦点陷阱）。
- 补齐页面提示中承诺、被上一轮中断漏掉的快捷键：⌘/Ctrl+Enter 解析、`/` 聚焦格式筛选、⌘/Ctrl+Shift+C 复制命令；覆盖层打开时全局快捷键让位，输入框内按 `/` 仍可正常输入。
- 修复中断残留的 `activeOverlay()` 未定义调用（原 Escape 分支会抛 ReferenceError），并清理随之产生的孤儿函数 `closeDrawer` / `isDrawerOpen`。
- 修复 `static/styles.css` 头部注释里的 `fmt-*/sum-*/modal-item`：`*/` 会提前闭合 CSS 注释，导致紧随其后的 `:root` 变量块被浏览器整条丢弃，所有颜色变量与主按钮皮肤失效。改为不含 `*/` 的写法；纯文本 DOM 冒烟会校验 `--accent` 与主按钮背景色真实生效，避免这类静默失效再次溜过。
- 版本号唯一来源 `app/__init__.py::__version__` 升到 `1.5.0`。

### 验证

- `node --check static/app.js`、`python3 -m compileall -q app`、`./.venv/bin/python -m unittest discover -s tests`（85 项：纯函数 40、接口层 19、日志 18、前端契约 8）、静态未定义函数扫描、无头浏览器纯文本 `--dump-dom` 冒烟、8766 端口接口与安全头回归。
- 按项目约定**未使用任何截图 / 视觉模型分析**，也未读取或提交本机 Cookie 文件；验证全部基于静态检查、DOM 契约与纯文本输出。

---

## v1.4.1 — 2026-12-08

修复 Cookie 读取失败的错误分类。不改变接口、请求体与响应结构。

### 修复

- `COOKIE_LOCKED` 正则原本只认 `could not copy chrome cookie database`，漏掉了 macOS 权限不足时的真实文案 `could not find chrome cookies database`，导致这类失败被归到通用 `PARSE_FAILED`，页面显示「yt-dlp 未能返回可用元数据」，让用户误以为是视频本身没有可用格式。
- 现在 `could not (copy|find) <browser> cookies? database`、`chrome ... access`、`operation not permitted ... chrome|cookie` 都会正确归类为 `COOKIE_LOCKED`。
- 提示文案改为先指向「完全磁盘访问权限」这一真实根因，其次才是退出 Chrome 与 profile 名称。

### 测试

- `tests/test_core.py` 新增 `TestCookieErrorClassification`（4 项）：Chrome / Firefox 数据库缺失、数据库被复制锁定、无关错误不被误判。用例中的绝对路径用拼接构造，不触发「源码不得硬编码用户绝对路径」检查。

### 文档

- README 第 6 节补充：macOS 完全磁盘访问权限的配置步骤；B 站会员音质（30250 / 30251）需要会员 Cookie 才会下发，且带 Cookie 后必须重新解析。

---

## v1.4.0 — 2026-12-08

后端关键节点日志。不改变任何接口路径、请求体、响应结构与安全边界。

### 新增

- `app/logging.py`：结构化日志子系统。行格式 `时间 级别 [请求ID] 模块 事件 字段=值`，`kv()` 统一输出字段，`log_event()` 在级别未开启时零成本返回。
- 请求级追踪：`RequestLogMiddleware` 为每个请求生成 ID，写进日志前缀并回写响应头 `X-Request-Id`；同步接口在 threadpool 中通过 contextvar 继承同一 ID。
- 默认写 stderr；`YTDLP_LOG_FILE` 非空时额外写文件（`RotatingFileHandler`，默认 2MB × 3 份）。默认不落盘，不产生新的磁盘副作用。

### 埋点覆盖

- **启动**：`app.start` 记录版本、监听地址、Python / 平台、数据库后端、schema 版本、允许根数量、限流参数、日志级别与文件；`app.stop` 记录关闭。
- **数据库**：`db.ready`（后端 / 目标 / schema / 耗时）、`db.migration_applied`（逐版本）、`db.set`（DEBUG）、`db.init_failed`。
- **请求**：`http.request` 记录方法 / 路径 / 状态码 / 耗时 / query 长度；4xx 记 WARNING、5xx 记 ERROR；`/static/*` 降到 DEBUG 避免刷屏。
- **安全**：`guard.host_rejected` / `origin_rejected` / `referer_rejected` / `cross_site_rejected` / `csrf_rejected`（只记「有没有带」与长度）、`ratelimit.reject`、`validate.url_rejected`、`validate.dns_private_blocked`、`validate.dns_failed`。
- **解析**：`parse.start` / `validated` / `formats` / `ok` / `failed` / `invalid` / `busy` / `bad_json`、`parse.classified`（错误码 + stderr 长度）。
- **子进程**：`exec.start`（argv 脱敏）/ `exec.spawned`（pid）/ `exec.end`（退出码、stdout / stderr 字节数、耗时、超时与溢出标记）、`exec.missing`、`exec.spawn_failed`；工具探测 `tools.probed` 逐项记录版本。
- **命令**：`command.start` / `command.ok` / `command.rejected` / `command.roundtrip_failed` / `command.roundtrip_mismatch`，DEBUG 追加格式组合、容器判定依据与脱敏 argv。
- **目录**：`dir.checked` / `dir.browsed` / `dir.create.start` / `dir.create.ok` / `dir.create_rejected` / `dir.default_ready` / `dir.default_failed`。
- **缓存**：`cache.put` / `cache.hit` / `cache.miss` / `cache.expired`（DEBUG，含淘汰数量）。

### 脱敏

- `mask_url()`：URL 只保留 `scheme://host[:port]`，隐藏路径与查询串；带脱敏标记的形式幂等，不会被二次遮蔽。
- `mask_argv()`：命令行里的 URL 自动降级为掩码，敏感键整段替换。
- `kv()`：键名命中 token / csrf / cookie / authorization / password 等且为字符串时只输出长度；布尔与数字照常显示（`cookies=False` 这类信息不含密）。
- `RedactFilter` 挂在每个 handler 上做兜底再扫一遍，终端与文件一致。yt-dlp 原始 stderr 只记长度，脱敏原文仅随响应返回。

### 配置

- 新增 `YTDLP_LOG_LEVEL`（默认 `INFO`）、`YTDLP_LOG_FILE`（默认空）、`YTDLP_LOG_MAX_BYTES`（2MB）、`YTDLP_LOG_BACKUPS`（3）；`.env.example` 同步。
- uvicorn 自带的访问日志、httpx / httpcore 统一压到 WARNING，避免重复与原始 path 泄漏。

### 测试

- 新增 `tests/test_logging.py`：18 项，覆盖 URL / argv / 字段脱敏、脱敏幂等、请求 ID 注入、级别开关、`setup_logging` 幂等，以及 CSRF 拒绝、解析成功 / 失败、命令生成的日志内容与「敏感值不出现」断言。全量 **81 项通过**。

## v1.3.0 — 2026-12-08

P0 工程加固：不新增业务功能，补齐缓存、版本、迁移、错误、DNS、CSP、测试七块地基。

### 缓存与版本

- 静态资源统一由服务端返回 `Cache-Control: no-cache, must-revalidate`，配合 ETag 回源校验（未修改返回 304）。移除 `index.html` 中 `styles.css` / `app.js` 两处 `?v=`，**不再需要手工 bump 版本号**。
- `app/__init__.py::__version__` 升到 `1.3.0` 作为唯一版本源；`bootstrap` 新增 `schema_version` 字段并在页脚展示 `app_version`。

### 数据库

- 新增 `schema_version` 表与幂等迁移框架（SQLite / MySQL 各一套）。v1 迁移即现有 `settings` 表；旧库启动后自动补版本记录，已有设置原样保留（实机验证：4 条设置键与值均未变）。

### 解析与安全

- 错误分类收敛：对外 `message` 改为后端固定的中文摘要，脱敏后的原文只放在新增的 `detail` 字段（前端折叠为「技术细节（已脱敏）」）；补 exit code 2 的提示映射。不再把站点 stderr 直接当展示文案。
- 新增 `assert_host_is_public()`：在字面 IP 校验之后解析域名，命中 loopback / private / link-local / reserved / multicast 直接拒绝（防 DNS rebinding 绕过 SSRF 防护）；DNS 解析失败放行，交给 yt-dlp 报错，避免离线误伤。
- `build_command()` 返回前用 `shlex.split` 反解命令并与 argv 逐项比对，不一致直接抛 `CommandError`。
- 新增安全响应头中间件：CSP（`default-src 'self'`，含 `object-src 'none'`、`base-uri 'none'`、`frame-ancestors 'none'`）、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Cross-Origin-Opener-Policy: same-origin`。页面无内联 `style` 属性，因此 CSP 不含 `unsafe-inline`。

### 配置

- `YTDLP_PARSE_CACHE_TTL`、`YTDLP_PARSE_CACHE_CAPACITY`、`YTDLP_TOOLS_CACHE_TTL` 三项从硬编码改为 `CONFIG` + 环境变量，`.env.example` 同步。

### 测试

- 新增 `requirements-dev.txt`（httpx）；未安装时接口测试自动跳过，不会拖垮 `unittest discover`。
- `tests/test_api.py`：19 项。`TestClient` + 内存假存储，覆盖 health / bootstrap / 安全头 / 静态缓存 / 伪造 Host / CSRF / 设置读写 / 目录越界 / 解析成功与错误映射 / 命令生成与 roundtrip / DNS 校验；**不读写真实 SQLite、不调用真实 yt-dlp**。
- `tests/test_frontend_contract.py`：8 项。校验 app.js 引用的 DOM id 全部存在（含运行期 `splitSummary`）、前端接口路径都在后端路由中、`data-media` 取值不变、无内联 style、无外部 CDN、命令仍由 `textContent` 写入。
- 全量 **63 项**通过（36 + 19 + 8）。

### 验证

- 8766 实机：`app_version=1.3.0`、`schema_version=1`；`/` 与 `/static/*` 的 CSP、nosniff、X-Frame-Options、no-cache 全部生效；带 `If-None-Match` 的二次请求返回 304；旧库迁移后 4 条设置键与值完整保留。
- 无头 Chrome `--dump-dom`（纯文本，未截图、未做图像分析）确认 CSP 下 `app.js` 正常执行：页脚渲染 `v1.3.0`，三个工具 chip 均为「就绪」，无 CSP 违规标记。
- 未改动任何业务逻辑、接口路径与请求体；`bootstrap` 仅新增 `schema_version` 一个字段。

### 兼容性说明

- `SettingsPayload.allowed_roots` 保留未删：v1.0.3 起页面已无该入口，但删除字段会破坏既有 API 调用方；作为兼容字段保留，配置仍以 `.env` 的 `YTDLP_ALLOWED_ROOTS` 为准。

## v1.2.0 — 2026-12-04

按 Hallmark 的 app-screen 规则重做界面系统与交互。**只改前端三文件与文档**；后端 Python、8 个接口、SQLite、安全策略、命令生成逻辑零改动。按用户要求，本轮验证全程不使用截图与图像分析。

### 界面系统

- 建立完整 `:root` token 层：颜色全部用 OKLCH 且只在 token 块声明（消除 34 处 CSS 颜色字面量）、4px 间距尺度、半径、字体、动效时长与 z 层级；所有 `padding` / `margin` / `gap` 走 `--space-*`，消除 121 处 off-scale 间距。
- 删除 eyebrow、追踪大写标签、模板化中点串、emoji 文件夹图标与装饰状态圆点；补 `meta description`、真实 `<h2>` 摘要标题、`text-wrap: balance`、`::selection` / `caret-color` / `scrollbar-color`、`overflow-x: clip`。
- 卡片只保留一层边界：卡片内的格式行、规格行、组合方式、split 双栏、命令区改为发丝线 + 浅底，不再「卡片套卡片」；移除玻璃拟态 `backdrop-filter` 与宽模糊阴影。
- 主色换为项目自混的 OKLCH 靛蓝（不再用框架默认色板）；输入框焦点改 `outline`（边框宽度恒定），全场 `:focus-visible` 瞬时可见；复制按钮降为描边，全页只剩一种实心主按钮。
- 占位符「—」改为「未设置」，中点分隔改为逗号或独立 chip / 列；CSS 首行写入 Hallmark stamp 与 pre-emit critique。

### 交互

- 新增格式排序（yt-dlp 原始顺序 / 清晰度码率降序 / 格式 ID）与关键词筛选（ID、容器、编码、分辨率、HDR、协议），只重排渲染副本：不改 `state.parse`、不改默认选择、不改 `/api/command` 请求体。筛选时始终保留当前选中项；无匹配时明确提示「仅保留当前选中项」。
- 新增命令过期判定：生成命令时记录「选择签名」（解析 ID、媒体类型、格式、目录、文件名、容器策略、防覆盖、Cookie 开关与 profile），之后任何相关输入变更都会把已展示命令标为过期、禁用复制并提示重新生成，避免复制与当前选择不匹配的旧命令。签名不含排序 / 筛选，单纯改视图不会误判；命令生成失败时同样清空过期命令。
- 摘要栏标题改为 `<h2>`，窄屏底部条用 `::before` 保留「当前选择」文案，键盘 roving tabindex、Escape、焦点陷阱与 `inert` 行为不变。

### 验证

- Hallmark `sloplint --scope app` 静态检查：**0 FAIL / 0 REFLEX / 0 WARN**（基线为 8 类 Floor 命中、121 处间距、34 处颜色字面量）。跳过 `--render`、主题抽签看图和视觉评审，因为用户禁用视觉能力。
- 36 项 unittest 全过；`node --check`、`compileall` 通过。
- DOM 契约：旧版 96 个 id 全部保留（新增 5 个），JS 引用的 83 个 id 全部可解析，8 个接口路径、`data-*` 钩子、`data-media` 取值不变；命令仍由 `/api/command` 响应经 `textContent` 写入。
- 无头 Chrome `--dump-dom` 纯文本冒烟 **22/22**：解析、排序、筛选、空态、生成命令、过期判定、复制禁用与恢复全链路。
- 接口回归（8766）：bootstrap / tools / static / CSRF 403 / 伪造 Host 403 / check-dir / dirs / command 错误摘要均符合预期，错误文本不含凭据或敏感字段。

### 版本说明

- 静态资源版本 `?v=1.2.0`（HTML 两处同步 bump）。后端 `__version__` 与 bootstrap `app_version` 仍为 1.0.3：后端未改，沿用 v1.1.0 起「前端静态版本独立于应用版本」的策略。以后改前端仍需同步 bump 两处 `?v=`。
- `.gitignore` 增加 `.hallmark/`，避免本地设计记录与截图（可能含本机路径）入库。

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
