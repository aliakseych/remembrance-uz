"""Application factory: uvicorn --factory app.main:create_app"""
import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import admin, db, i18n, public
from .config import Settings, load_settings
from .security import AdminAuth, Guard, RateLimiter, log, purge
from .web import STATIC, get_db, templates


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db.init(settings)
    limiter = RateLimiter()

    def clean_up():
        limiter.prune()
        conn = db.connect(settings.db_path)
        try:
            purge(conn)
        finally:
            conn.close()

    async def clean_up_hourly():
        while True:
            await asyncio.sleep(3600)
            try:
                await asyncio.to_thread(clean_up)
            except Exception:
                log.exception("Hourly clean-up failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        clean_up()
        task = asyncio.create_task(clean_up_hourly())
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.limiter = limiter
    app.state.auth = AdminAuth(settings)
    app.add_middleware(Guard, secure=settings.cookie_secure)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/healthz")
    def healthz(conn=Depends(get_db)):
        conn.execute("SELECT 1 FROM people LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.get("/robots.txt")
    def robots():
        return PlainTextResponse("User-agent: *\nDisallow: /admin\n")

    app.include_router(admin.router)
    app.include_router(public.router)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException):
        path = request.url.path.split("/", 2)
        if exc.status_code != 404 or path[1] in ("static", "admin"):
            return PlainTextResponse(exc.detail, exc.status_code, exc.headers)
        slug = path[1] if path[1] in i18n.SLUGS else i18n.preferred_slug(
            request.cookies.get("lang"), request.headers.get("accept-language", ""))
        conn = db.connect(settings.db_path)
        try:
            return templates.TemplateResponse(request, "404.html", {
                "t": i18n.Translator(conn, i18n.SLUGS[slug]), "rest": "", "query": "", "section": ""}, status_code=404)
        finally:
            conn.close()

    @app.exception_handler(RequestValidationError)
    def bad_address(request: Request, exc: RequestValidationError):
        # Path and query parameters are the only validated input: a wrong one is a wrong address.
        return http_error(request, HTTPException(404))

    return app
