"""Application factory.

CORS is the only configuration of substance. The frontend runs on its own dev
server during development, so the browser treats it as a different origin from
this API even though both are local; without an explicit allowance every
request fails in a way that looks like the server being down.

Deployed, the API can also serve the built frontend (``MNEM_FRONTEND_DIST``).
Site and data then share one origin, so the browser never needs CORS at all.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.api.routes import router
from src.query.answer_cache import AnswerCache
from src.utils.config import settings
from src.utils.logger import configure_logging, get_logger

log = get_logger(__name__)


def create_app() -> FastAPI:
    """Build the application."""
    configure_logging()

    app = FastAPI(
        title="Maine News Ecosystem Map",
        description=(
            "Read-only access to the collected outlet registry. Every answer carries "
            "a survey note stating what has and has not been surveyed; absence of an "
            "outlet is never the same claim as absence of collection."
        ),
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.api_cors_origins,
        allow_origin_regex=settings.api_cors_origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    # The network and boundary payloads are several hundred KB of JSON that
    # compresses about tenfold; a free instance's first load is slow enough.
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.include_router(router)

    # Per application rather than per module, so each app built in a test
    # starts with an empty cache and a stubbed answer never leaks between them.
    app.state.answer_cache = (
        AnswerCache(settings.ask_answer_cache_size, settings.ask_answer_cache_ttl_s)
        if settings.ask_answer_cache_size > 0
        else None
    )

    # Mounted after the API routes, which therefore always win. The interface
    # is a single page with no client-side routes, so "/" is its only entry.
    dist = settings.frontend_dist
    if dist is not None and (dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(dist / "index.html")

    log.info(
        "api.created",
        cors_origins=settings.api_cors_origins,
        frontend=str(dist) if dist else None,
    )
    return app


app = create_app()
