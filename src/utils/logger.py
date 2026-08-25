"""Structured logging.

structlog is wired *through* the standard library rather than writing straight
to stderr, so that one pipeline handles both our own events and third-party
library logs (uvicorn, sqlalchemy, httpx2), and both land in the rotating file
under ``logs/``.

That file is an audit trail, not debug noise. Collection runs produce research
data, so being able to reconstruct after the fact what the agent searched,
what it proposed, and what a human decided is part of the deliverable. Every
line emitted during a run carries its ``run_id`` via contextvars.

Console output is human-readable in development and JSON in production; the
file always gets the same rendering as the console for consistency.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Any

import structlog

from src.utils.config import REPO_ROOT, settings

LOG_DIR = REPO_ROOT / "logs"
LOG_FILE = LOG_DIR / "mnem.log"

_configured = False

# Processors applied to our own events and, via foreign_pre_chain, to records
# from third-party stdlib loggers so both render identically.
_SHARED_PROCESSORS: list[Any] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    structlog.processors.StackInfoRenderer(),
    structlog.processors.UnicodeDecoder(),
]


def configure_logging(*, force: bool = False) -> None:
    """Install the structlog/stdlib pipeline. Idempotent."""
    global _configured
    if _configured and not force:
        return

    LOG_DIR.mkdir(exist_ok=True)
    level = getattr(logging, settings.log_level)

    structlog.configure(
        processors=[
            *_SHARED_PROCESSORS,
            # Hands the event dict to the stdlib formatter below rather than
            # rendering here, which is what lets one formatter serve both
            # structlog events and foreign log records.
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if settings.log_json
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )
    # The file is an audit trail, so it is always JSON regardless of console
    # rendering - grepping a run out of it should not depend on a dev setting.
    file_formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
    )

    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    file_handler = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(file_formatter)
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(formatter)
    root.addHandler(console)

    # SQLAlchemy's INFO tier echoes every statement, and httpx logs a line per
    # request; both drown out the events that matter during a sweep.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    _configured = True


def get_logger(name: str | None = None) -> Any:
    """Return a bound logger, configuring logging on first use."""
    configure_logging()
    return structlog.get_logger(name)


def bind_run(run_id: str, **extra: Any) -> None:
    """Attach a run id to every subsequent log line on this task.

    Uses contextvars, so it propagates into the concurrent enrichment branches
    without being threaded through function arguments.
    """
    structlog.contextvars.bind_contextvars(run_id=run_id, **extra)


def clear_run() -> None:
    """Drop run-scoped context bindings."""
    structlog.contextvars.clear_contextvars()


def log_path() -> Path:
    """Location of the rotating audit log, for CLI messages."""
    return LOG_FILE
