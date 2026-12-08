"""FastAPI 应用装配：只服务本机回环地址上的页面。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import router as api_router
from .config import CONFIG, STATIC_DIR
from .files import ensure_default_dirs
from .security import LocalGuardMiddleware, ResponseHeadersMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 首次启动创建默认输出目录（仅限 Downloads 白名单内）；失败不阻断服务。
    ensure_default_dirs([CONFIG.default_audio_dir, CONFIG.default_video_dir])
    yield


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

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(api_router)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)
