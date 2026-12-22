"""Routes.

Four endpoints, deliberately. Anything the interface needs beyond these is a
sign that logic is leaking out of ``src/query`` and into the transport.

    POST /ask             ask one question, get a grounded answer
    POST /ask/stream      the same, with the agent's steps as server-sent events
    GET  /boundaries      the 529 municipal polygons, once
    GET  /boundaries/{unit}  county, House or Senate district polygons, once each
    GET  /municipalities  the 529 attribute rows, once
    GET  /districts       House and Senate districts and the towns each holds
    GET  /health          liveness
    GET  /news/summary    the news window: counts, caveats, what needs review
    GET  /news/coverage   per-town and per-county story counts for one view
    GET  /news/stories    the stories behind one place's count
    GET  /news/trend      stories a week for one place, or all of Maine
    GET  /news/network    the outlet-to-place coverage graph
    GET  /news/deserts    each place's coverage category, for the desert map

The two geography endpoints are separate because their payloads differ by an
order of magnitude and the map needs both for different reasons: geometry to
draw, attributes to label and to colour. ``boundaries.geojson`` carries only a
GEOID per feature, so a map with no attribute rows cannot tell a town from an
unorganized territory - which is a distinction the interface must render.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from src.api.guard import AskRefusedError, client_key, guard
from src.geo.store import GeoNotIngestedError, GeoStore
from src.models.llm_client import BudgetExceededError
from src.query.agent import QueryAgent
from src.query.answer_cache import AnswerCache
from src.query.schemas import Answer, AskRequest
from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, Any]:
    """Liveness, plus whether the geography needed to draw anything is present."""
    store = GeoStore()
    return {"status": "ok", "geography_ingested": store.is_ingested()}


def _spent(agent: QueryAgent | None) -> float:
    """What a question cost so far; zero if the agent never got far enough to spend."""
    tracker = getattr(agent, "tracker", None)
    return float(getattr(tracker, "cost_usd", 0.0) or 0.0)


def _answer_cache(http: Request) -> AnswerCache | None:
    return getattr(http.app.state, "answer_cache", None)


def _precheck(request: AskRequest, http: Request) -> tuple[str | None, Answer | None]:
    """Refuse a question, or find it already answered, before any spend.

    Returns the question's cache key and, when the same question was answered
    on the same data, that answer. A cached answer costs nothing, so it is
    served ahead of the spend and rate limits: the front page's example
    questions keep working after the day's budget is gone.
    """
    if not settings.ask_enabled:
        raise HTTPException(
            status_code=503, detail="Questions are switched off on this deployment."
        )

    cache = _answer_cache(http)
    key = cache.key(request.question, request.history) if cache is not None else None
    if cache is not None and key is not None:
        cached = cache.get(key)
        if cached is not None:
            log.info("api.answer_cache_hit", question=request.question[:120], hits=cache.hits)
            return key, cached

    try:
        guard.check(
            client_key(
                http.headers.get("x-forwarded-for"), http.client.host if http.client else None
            )
        )
    except AskRefusedError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    return key, None


async def _answer(
    request: AskRequest,
    on_step: Callable[[str], None] | None = None,
) -> Answer:
    """Answer one question from collected data, as an ``HTTPException`` on failure.

    A fresh ``QueryAgent`` per request, for two reasons. Its ``UsageTracker``
    carries a spend ceiling, and a shared one would accumulate across every
    caller until the whole service refused to answer. Its store replays the
    collection log on construction, so a question asked after a review reflects
    that decision rather than a snapshot taken at boot.
    """
    agent: QueryAgent | None = None
    try:
        # Construction is inside the try on purpose. Building the agent reads
        # the Anthropic key and raises if it is unset, and an exception raised
        # outside a handler's try bypasses the CORS middleware - so the browser
        # reports a CORS failure and the real cause never reaches the console.
        agent = QueryAgent()
        if on_step is None:
            answer = await agent.ask(request.question, history=request.history)
        else:
            answer = await agent.ask(request.question, history=request.history, on_step=on_step)
    except BudgetExceededError as exc:
        guard.record(exc.spent)
        # 429 rather than 500: the request was well-formed and the service is
        # healthy, it has simply spent its allowance.
        log.warning("api.budget_exceeded", spent=exc.spent)
        raise HTTPException(
            status_code=429,
            detail=(
                "This request would exceed the configured spend ceiling "
                f"(${exc.ceiling:.2f}). Raise MNEM_RUN_COST_CEILING_USD to continue."
            ),
        ) from exc
    except RuntimeError as exc:
        # Missing or rejected credentials. 503 rather than 500: the service is
        # correctly built and simply not configured, and the detail says how.
        # Ordered after BudgetExceededError, which subclasses RuntimeError and
        # would otherwise be caught here and reported as a config problem.
        log.error("api.not_configured", error=str(exc))
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        guard.record(_spent(agent))
        log.exception("api.ask_failed", question=request.question[:120])
        if type(exc).__name__ == "APIConnectionError":
            raise HTTPException(
                status_code=502,
                detail=(
                    "The question could not be answered: Claude's API could not be "
                    "reached. If this is a new deploy, check that ANTHROPIC_API_KEY "
                    "is set to the key alone, with nothing before or after it."
                ),
            ) from exc
        raise HTTPException(
            status_code=502, detail=f"The question could not be answered: {exc}"
        ) from exc

    guard.record(_spent(agent))
    return answer


async def _answer_and_keep(
    request: AskRequest,
    http: Request,
    key: str | None,
    on_step: Callable[[str], None] | None = None,
) -> Answer:
    answer = await _answer(request, on_step)
    cache = _answer_cache(http)
    if cache is not None and key is not None:
        cache.put(key, answer)
    return answer


@router.post("/ask", response_model=Answer)
async def ask(request: AskRequest, http: Request, response: Response) -> Answer:
    """Answer one question from collected data, in one response."""
    key, cached = _precheck(request, http)
    if cached is not None:
        response.headers["X-Answer-Cache"] = "hit"
        return cached
    return await _answer_and_keep(request, http, key)


# A comment line sent while the agent is quiet, so a proxy does not close a
# connection that is only waiting on a long think.
KEEPALIVE_S = 15.0
# Answers still running after their reader left. Held so they are not garbage
# collected mid-answer; they finish, are paid for, and are kept in the cache.
_unattended: set[asyncio.Task[Answer]] = set()


def _event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _finish_unattended(task: asyncio.Task[Answer]) -> None:
    _unattended.discard(task)
    if not task.cancelled() and task.exception() is not None:
        log.info("api.ask_unattended_failed", error=str(task.exception()))


@router.post("/ask/stream")
async def ask_stream(request: AskRequest, http: Request) -> StreamingResponse:
    """Answer one question, saying what the agent is doing as it does it.

    Server-sent events, in order: any number of ``step`` events
    (``{"label": ...}``), then exactly one of ``answer``
    (``{"answer": Answer, "cached": bool}``) or ``error``
    (``{"status": int, "detail": str}``). Refusals before any work starts are
    ordinary HTTP errors, as from ``/ask``.
    """
    key, cached = _precheck(request, http)

    async def events() -> AsyncIterator[str]:
        if cached is not None:
            yield _event("answer", {"answer": cached.model_dump(mode="json"), "cached": True})
            return

        loop = asyncio.get_running_loop()
        steps: asyncio.Queue[str] = asyncio.Queue()

        def on_step(label: str) -> None:
            # Fetches run in worker threads; the queue belongs to this loop.
            loop.call_soon_threadsafe(steps.put_nowait, label)

        task = asyncio.create_task(_answer_and_keep(request, http, key, on_step))
        waiting: asyncio.Future[str] | None = None
        try:
            while not task.done():
                waiting = asyncio.ensure_future(steps.get())
                done, _ = await asyncio.wait(
                    {task, waiting}, timeout=KEEPALIVE_S, return_when=asyncio.FIRST_COMPLETED
                )
                if waiting in done:
                    yield _event("step", {"label": waiting.result()})
                    continue
                waiting.cancel()
                if not done:
                    yield ": keepalive\n\n"
            while not steps.empty():
                yield _event("step", {"label": steps.get_nowait()})
            try:
                answer = task.result()
            except HTTPException as exc:
                yield _event("error", {"status": exc.status_code, "detail": exc.detail})
                return
            except Exception as exc:  # pragma: no cover - _answer maps its own failures
                log.exception("api.ask_stream_failed")
                yield _event("error", {"status": 502, "detail": f"Something went wrong: {exc}"})
                return
            yield _event("answer", {"answer": answer.model_dump(mode="json"), "cached": False})
        finally:
            if waiting is not None and not waiting.done():
                waiting.cancel()
            if not task.done():
                _unattended.add(task)
                task.add_done_callback(_finish_unattended)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # No caching or buffering between here and the browser, or the steps
        # arrive all at once with the answer.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/boundaries")
async def boundaries() -> FileResponse:
    """The municipal boundary set, as a GeoJSON FeatureCollection.

    Served as a file rather than parsed and re-serialized: it is static, ~400 KB,
    and the interface fetches it once per session. Letting the browser cache it
    is the whole point - geometry must not travel per message.
    """
    store = GeoStore()
    if not store.boundaries_path.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                "No municipal boundary set has been ingested. Run `python main.py geo fetch`. "
                "Until then nothing is mappable."
            ),
        )
    return FileResponse(
        store.boundaries_path,
        media_type="application/geo+json",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/boundaries/county")
async def county_boundaries() -> FileResponse:
    """County boundaries, the coarser of the two map units.

    A separate file rather than a query parameter on ``/boundaries`` so the
    browser caches each independently: the interface loads whichever the reader
    switches to, once, and never refetches either.
    """
    store = GeoStore()
    if not store.county_boundaries_path.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                "No county boundaries have been ingested. Run `python main.py geo fetch`, "
                "which now fetches counties alongside municipalities."
            ),
        )
    return FileResponse(
        store.county_boundaries_path,
        media_type="application/geo+json",
        headers={"Cache-Control": "public, max-age=86400"},
    )


NO_DISTRICTS = "No legislative districts have been ingested. Run `python main.py geo districts`."


@router.get("/boundaries/{chamber}")
async def district_boundaries(chamber: Literal["house", "senate"]) -> FileResponse:
    """One chamber's legislative districts, the map's third unit.

    Declared after ``/boundaries/county`` so that path keeps its own route.
    """
    store = GeoStore()
    path = store.district_boundaries_path(chamber)
    if not path.exists():
        raise HTTPException(
            status_code=503,
            detail=NO_DISTRICTS,
        )
    return FileResponse(
        path,
        media_type="application/geo+json",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/districts")
async def districts() -> dict[str, Any]:
    """House and Senate districts, each with its towns and their share of residents.

    The map rolls town values up with this, and names a district's towns on
    hover. A town split between districts appears in each, with the share of
    its residents that lives there.
    """
    payload = GeoStore().read_districts()
    if payload is None:
        raise HTTPException(
            status_code=503,
            detail=NO_DISTRICTS,
        )
    return payload


@router.get("/counties")
async def counties() -> dict[str, Any]:
    """Attribute rows for Maine's 16 counties."""
    store = GeoStore()
    try:
        rows = store.read_counties()
    except GeoNotIngestedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"counties": [row.model_dump(mode="json") for row in rows]}


@router.get("/municipalities")
async def municipalities() -> dict[str, Any]:
    """Attribute rows for all 529 subdivisions, plus their provenance.

    The manifest rides along because a published number has to be traceable to
    a TIGER vintage, and the interface is where that gets shown.
    """
    store = GeoStore()
    try:
        rows = store.read_municipalities()
        manifest = store.read_manifest()
    except GeoNotIngestedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "manifest": manifest.model_dump(mode="json"),
        "municipalities": [row.model_dump(mode="json") for row in rows],
    }


# --- news ---------------------------------------------------------------------


def _news_store() -> Any:
    from src.news.store import DEFAULT_NEWS_DB, NewsStore

    if not DEFAULT_NEWS_DB.exists():
        raise HTTPException(
            status_code=503,
            detail="No news window has been ingested. Run `python main.py news run`.",
        )
    return NewsStore()


def _days(start: date | None, end: date | None) -> tuple[str | None, str | None]:
    """A date range as the ISO days the store compares, refused if it runs backwards."""
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="The start date is after the end date.")
    return (start.isoformat() if start else None, end.isoformat() if end else None)


@router.get("/news/summary")
async def news_summary(start: date | None = None, end: date | None = None) -> dict[str, Any]:
    """Window, counts, and the review lists (unverified home towns, unresolved names).

    ``start`` and ``end`` narrow the counts and the breakdown to the stories
    dated between them, inclusive.
    """
    from src.news import query

    first, last = _days(start, end)
    return query.summary(_news_store(), first, last)


@router.get("/news/coverage")
async def news_coverage(
    view: Literal["about", "published"] = "about",
    include_mentioned: bool = False,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Story counts per town, per county and per legislative district.

    ``about`` counts distinct stories by the places Claude tagged; ``published``
    counts outlet copies at each outlet's home town. ``start`` and ``end`` count
    only the stories dated between them, inclusive.
    """
    from src.news import query

    first, last = _days(start, end)
    try:
        return query.coverage(
            _news_store(), view, include_mentioned=include_mentioned, start=first, end=last
        )
    except GeoNotIngestedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/news/stories")
async def news_stories(
    # A town (10 digits), a county (5) or a district ("H007", "S030").
    geoid: str = Query(min_length=4, max_length=10, pattern=r"^(\d{5}|\d{10}|[HS]\d{3})$"),
    view: Literal["about", "published"] = "about",
    include_mentioned: bool = False,
    limit: int = Query(default=200, ge=1, le=1000),
    all_scopes: bool = False,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """The stories behind one town's, county's or district's count, dated
    between ``start`` and ``end`` when either is given."""
    from src.news import query

    first, last = _days(start, end)
    return query.stories_for(
        _news_store(),
        geoid,
        view,
        include_mentioned=include_mentioned,
        limit=limit,
        all_scopes=all_scopes,
        start=first,
        end=last,
    )


@router.get("/news/trend")
async def news_trend(
    # As for /news/stories; left out, all of Maine.
    geoid: str | None = Query(
        default=None, min_length=4, max_length=10, pattern=r"^(\d{5}|\d{10}|[HS]\d{3})$"
    ),
    view: Literal["about", "published"] = "about",
    include_mentioned: bool = False,
) -> dict[str, Any]:
    """Stories a week across the whole window for one town, county or district,
    or for all of Maine, with the latest full weeks against the weeks before."""
    from src.news import query

    return query.trend(_news_store(), geoid, view, include_mentioned=include_mentioned)


@router.get("/news/network")
async def news_network(start: date | None = None, end: date | None = None) -> dict[str, Any]:
    """Outlets, places and the links between them, for the network view.

    Unfiltered: every toggle in the interface filters this one payload, so
    switching any of them is instant and never refetches. The dates are the
    exception, ``start`` and ``end`` building it from the stories between them.
    """
    from src.news import query

    first, last = _days(start, end)
    try:
        return query.network(_news_store(), start=first, end=last)
    except GeoNotIngestedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/news/deserts")
async def news_deserts() -> dict[str, Any]:
    """Every place's category on the desert map, with the rule and the caveat.

    Computed from the same tags as the other views, so a desert on this map is
    always a place the "written about" view shows with no civic story.
    """
    from src.news import deserts

    try:
        return deserts.deserts(_news_store())
    except GeoNotIngestedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
