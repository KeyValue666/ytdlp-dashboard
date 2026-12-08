"""FastAPI 应用装配：只服务本机回环地址上的页面。"""

from __future__ import annotations

import logging
import platform
import sys
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import router as api_router
from .config import CONFIG, STATIC_DIR
from .files import ensure_default_dirs
from .logging import elapsed_ms, get_logger, log_event
from .security import LocalGuardMiddleware, RequestLogMiddleware, ResponseHeadersMiddleware
from .state import STORE

_log = get_logger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    started = time.perf_counter()
    # 首次启动创建默认输出目录（仅限 Downloads 白名单内）；失败不阻断服务。
    ensure_default_dirs([CONFIG.default_audio_dir, CONFIG.default_video_dir])
    log_event(
        _log,
        logging.INFO,
        "app.start",
        version=__version__,
        url=f"http://{CONFIG.host}:{CONFIG.port}",
        python=platform.python_version(),
        platform=sys.platform,
        db=CONFIG.db_backend,
        schema=STORE.schema_version,
        roots=len(CONFIG.allowed_roots),
        allow_any_dir=CONFIG.allow_any_output_dir,
        parse_timeout=CONFIG.parse_timeout,
        rate=f"{CONFIG.rate_limit}/{CONFIG.rate_window}s",
        log_level=CONFIG.log_level,
        log_file=CONFIG.log_file or None,
        ms=elapsed_ms(started),
    )
    yield
    log_event(_log, logging.INFO, "app.stop", version=__version__)


app = FastAPI(
    title="yt-dlp Dashboard",
    version=__version__,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)

# CORS 白名单只允许本机页面；配合 LocalGuardMiddleware 主动拒绝其它来源。
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(CONFIG.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
    max_age=0,
)
# 后添加的中间件位于最外层，先于 CORS 执行，能主动拒绝非法 Host / Origin。
app.add_middleware(LocalGuardMiddleware)
# 最外层统一补安全响应头与静态资源缓存策略。
app.add_middleware(ResponseHeadersMiddleware)
# 再外层记录每个请求：能覆盖被安全中间件直接拒绝的 403。
app.add_middleware(RequestLogMiddleware)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(api_router)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)
