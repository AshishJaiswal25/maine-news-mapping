"""Application factory.

CORS is the only configuration of substance. The frontend runs on its own dev
server during development, so the browser treats it as a different origin from
this API even though both are local; without an explicit allowance every
request fails in a way that looks like the server being down.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routes import router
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

    app.include_router(router)
    log.info("api.created", cors_origins=settings.api_cors_origins)
    return app


app = create_app()
