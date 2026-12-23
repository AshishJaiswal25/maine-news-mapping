#!/usr/bin/env python3
"""Maine News Ecosystem Map - command line entry point.

    python main.py doctor                                  check configuration
    python main.py geo fetch                                ingest municipal boundaries
    python main.py geo resolve "Machias" "Rangeley"          name -> GEOID
    python main.py discover "Washington County, Maine"      run a sweep
    python main.py review                                   decide on candidates
    python main.py runs                                     recent runs and cost
    python main.py status <thread-id>                        inspect a paused run
    python main.py news run                                 ingest, fetch text, dedup (free)
    python main.py news geotag --sample 20                  check tagging quality first
    python main.py news geotag                              tag the whole window (paid)

A discovery sweep stops at a human review step by design. Nothing enters the
registry until a person approves it - see src/agent/nodes.py::review.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Annotated, Any

import typer

from src.agent.agent import EcosystemAgent, RunOutcome
from src.agent.repository import JsonlRepository
from src.agent.schemas import ReviewDecision
from src.geo import Gazetteer, GeoStore, tiger
from src.geo.store import GeoNotIngestedError
from src.utils.config import settings
from src.utils.logger import configure_logging, get_logger, log_path

if TYPE_CHECKING:
    from src.news.geotag import StoryTagger

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Map how information is produced, distributed, and consumed across Maine.",
)
geo_app = typer.Typer(
    no_args_is_help=True,
    help="Municipal boundaries and town-name resolution (deterministic, no model).",
)
app.add_typer(geo_app, name="geo")
arcgis_app = typer.Typer(
    no_args_is_help=True,
    help="Inspect the ArcGIS Online layers this project reads from.",
)
app.add_typer(arcgis_app, name="arcgis")
news_app = typer.Typer(
    no_args_is_help=True,
    help="Recent Maine news: Media Cloud ingest, article text, dedup, Claude geotags.",
)
app.add_typer(news_app, name="news")
log = get_logger("cli")


def _echo_outcome(outcome: RunOutcome) -> None:
    """Print a run result in a form that is useful without being noisy."""
    typer.echo("")
    typer.secho(outcome.summary_line(), bold=True)
    typer.echo(f"thread: {outcome.thread_id}")

    if outcome.unavailable:
        typer.secho("\nran without:", fg=typer.colors.YELLOW)
        for item in outcome.unavailable:
            typer.echo(f"  - {item}")

    if outcome.enrichment_failures:
        typer.secho(
            f"\nenrichment failed for {len(outcome.enrichment_failures)} candidate(s):",
            fg=typer.colors.YELLOW,
        )
        for key in outcome.enrichment_failures:
            typer.echo(f"  - {key}")

    if outcome.search_notes:
        typer.echo("\nsearch notes:")
        typer.echo(f"  {outcome.search_notes}")

    if outcome.error:
        typer.secho(f"\nerror: {outcome.error}", fg=typer.colors.RED)

    if outcome.awaiting_review:
        request = outcome.review_request or {}
        count = len(request.get("candidates", []))
        typer.secho(
            f"\n{count} candidate(s) staged and awaiting review.",
            fg=typer.colors.CYAN,
            bold=True,
        )
        typer.echo("Run:  python main.py review")


@app.command()
def doctor() -> None:
    """Check configuration and report what is and is not usable."""
    configure_logging()
    typer.secho("Maine News Ecosystem Map - configuration", bold=True)
    typer.echo(f"  env                {settings.env}")
    typer.echo(f"  model              {settings.llm_model}  (effort={settings.llm_effort.value})")
    typer.echo(f"  cost ceiling       ${settings.run_cost_ceiling_usd:.2f} per run")
    typer.echo(f"  audit log          {log_path()}")

    problems: list[str] = []
    warnings: list[str] = []

    if settings.anthropic_api_key:
        typer.secho("  anthropic key      set", fg=typer.colors.GREEN)
    else:
        typer.secho("  anthropic key      MISSING", fg=typer.colors.RED)
        problems.append(
            "ANTHROPIC_API_KEY is unset. langchain-anthropic reads the environment "
            "and does not use `ant auth login` profiles."
        )

    if not settings.contact_email:
        warnings.append(
            "MNEM_CONTACT_EMAIL is unset, so third-party sites are fetched with an "
            "unattributed User-Agent. Set it before any real sweep."
        )

    # ArcGIS Online: geocoding, layer queries, and publishing are all optional.
    # The check is a live call rather than a presence test, because a key that
    # is set but rejected looks identical to a working one until a sweep fails.
    from src.tools import arcgis_online

    if arcgis_online.is_configured():
        mode = "api key" if settings.arcgis_api_key else "client credentials"
        typer.secho(f"  arcgis auth        configured ({mode})", fg=typer.colors.GREEN)
        try:
            arcgis_online.check_credential()
            typer.secho("  arcgis token       accepted", fg=typer.colors.GREEN)
        except Exception as exc:
            typer.secho(f"  arcgis token       FAILED: {exc}", fg=typer.colors.RED)
            warnings.append(
                "An ArcGIS credential is set but was rejected; geocoding and feature "
                "queries will be unavailable."
            )
    else:
        typer.secho("  arcgis auth        not configured", fg=typer.colors.YELLOW)
        warnings.append(
            "No ArcGIS credential is set. Sweeps will run, but addresses will be left "
            "ungeocoded and nothing can be published. Set MNEM_ARCGIS_API_KEY, or both "
            "MNEM_ARCGIS_CLIENT_ID and MNEM_ARCGIS_CLIENT_SECRET."
        )

    layers = settings.arcgis_feature_services
    if layers:
        typer.secho(f"  arcgis layers      {len(layers)} configured", fg=typer.colors.GREEN)
    else:
        typer.secho("  arcgis layers      none configured", fg=typer.colors.YELLOW)
        warnings.append(
            "MNEM_ARCGIS_FEATURE_SERVICES is empty, so query_data and describe_layer "
            "are withheld from the agent. Geocoding is unaffected."
        )

    if warnings:
        typer.secho("\nwarnings:", fg=typer.colors.YELLOW, bold=True)
        for item in warnings:
            typer.echo(f"  - {item}")

    if problems:
        typer.secho("\nblocking problems:", fg=typer.colors.RED, bold=True)
        for item in problems:
            typer.echo(f"  - {item}")
        raise typer.Exit(code=1)

    typer.secho("\nReady to run a sweep.", fg=typer.colors.GREEN, bold=True)


@geo_app.command("fetch")
def geo_fetch(
    vintage: Annotated[
        int | None,
        typer.Option(
            "--vintage",
            help="TIGER vintage year, e.g. 2020. Omit for the current boundaries.",
        ),
    ] = None,
    simplify: Annotated[
        float,
        typer.Option(
            "--simplify",
            min=0.0,
            max=0.05,
            help="Simplification tolerance in degrees. 0 keeps full resolution (~7 MB).",
        ),
    ] = tiger.DEFAULT_SIMPLIFY_OFFSET,
) -> None:
    """Ingest Maine's county subdivisions from the Census TIGERweb service.

    Deterministic and re-runnable. This is the prerequisite for every map: it
    is what turns the town names in coverage claims into GEOIDs.
    """
    configure_logging()
    store = GeoStore()

    typer.echo(f"Fetching Maine county subdivisions (vintage={vintage or 'current'}) ...")
    try:
        municipalities = tiger.fetch_subdivisions(vintage)
        typer.echo(f"  {len(municipalities)} subdivisions")
        typer.echo(f"Fetching boundaries (simplify={simplify}) ...")
        geometries = tiger.fetch_geometries(vintage, simplify_offset=simplify)
        typer.echo(f"  {len(geometries)} boundaries")
        # Counties come from a separate service. Fetched in the same command so
        # the two units cannot drift to different vintages, which would make a
        # town-to-county rollup silently wrong at the edges.
        typer.echo("Fetching counties ...")
        counties = tiger.fetch_counties()
        county_geometries = tiger.fetch_county_geometries(simplify_offset=simplify)
        typer.echo(f"  {len(counties)} counties")
    except tiger.TigerError as exc:
        typer.secho(f"\nfetch failed: {exc}", fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc

    manifest = store.write(
        municipalities,
        geometries,
        vintage=str(vintage or "current"),
        simplify_offset=simplify,
        source=tiger.SERVICE_URL,
        counties=counties,
        county_geometries=county_geometries,
    )

    counts: dict[str, int] = {}
    for municipality in municipalities:
        counts[municipality.muni_type.value] = counts.get(municipality.muni_type.value, 0) + 1

    typer.echo("")
    typer.secho(
        f"Wrote {manifest.municipality_count} municipalities and "
        f"{manifest.county_count} counties to {store.directory}",
        bold=True,
    )
    for form, count in sorted(counts.items(), key=lambda item: -item[1]):
        typer.echo(f"  {form:14} {count:>4}")

    gazetteer = Gazetteer(municipalities)
    if gazetteer.ambiguous_keys:
        typer.secho(
            f"\n{len(gazetteer.ambiguous_keys)} name(s) are ambiguous and need a qualifier:",
            fg=typer.colors.YELLOW,
        )
        for key in sorted(gazetteer.ambiguous_keys):
            typer.echo(f"  {key}")


@geo_app.command("resolve")
def geo_resolve(
    names: Annotated[list[str], typer.Argument(help="Town names to resolve to GEOIDs.")],
) -> None:
    """Resolve town names to GEOIDs, reporting misses and ambiguity explicitly."""
    configure_logging()
    try:
        municipalities = GeoStore().read_municipalities()
    except GeoNotIngestedError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc

    gazetteer = Gazetteer(municipalities)
    colors = {
        "exact": typer.colors.GREEN,
        "normalized": typer.colors.GREEN,
        "ambiguous": typer.colors.YELLOW,
        "not_found": typer.colors.RED,
    }

    unresolved = 0
    for name in names:
        match = gazetteer.resolve(name)
        if not match.resolved:
            unresolved += 1
        typer.secho(
            f"{name:32} {match.outcome:11} {match.geoid or '-':12} {match.resolved_name or ''}",
            fg=colors.get(match.outcome),
        )
        if match.note:
            typer.echo(f"{'':32} {match.note}")

    if unresolved:
        raise typer.Exit(code=1)


@geo_app.command("population")
def geo_population(
    vintage: Annotated[
        int, typer.Option("--vintage", help="Population Estimates vintage year.")
    ] = 2024,
) -> None:
    """Ingest each subdivision's population from the Census Population Estimates.

    Free and deterministic. The desert map uses it to say how many people live
    in places without local news coverage.
    """
    from src.geo import population

    configure_logging()
    store = GeoStore()
    try:
        known = {m.geoid for m in store.read_municipalities()}
        payload = population.fetch(vintage)
    except (GeoNotIngestedError, population.PopulationError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc

    found = payload["population"]
    missing = sorted(known - set(found))
    store.write_population(payload)
    typer.secho(
        f"Wrote {len(found)} populations ({sum(found.values()):,} residents, "
        f"{payload['estimate']}) to {store.population_path}",
        bold=True,
    )
    if missing:
        typer.secho(
            f"{len(missing)} subdivisions have no estimate: {', '.join(missing[:10])}",
            fg=typer.colors.YELLOW,
        )


@geo_app.command("districts")
def geo_districts() -> None:
    """Ingest Maine's House and Senate districts and which towns each one holds.

    Free and deterministic. Boundaries come from TIGERweb; the town crosswalk
    places every 2020 Census block in its town and its district, so a split
    town's residents are divided exactly. Takes a few minutes.
    """
    from src.geo import districts

    configure_logging()
    store = GeoStore()
    try:
        municipalities = store.read_municipalities()
        towns = [m.geoid for m in municipalities]
        payload, boundaries = districts.fetch(
            {m.geoid: (m.longitude, m.latitude) for m in municipalities}
        )
    except (GeoNotIngestedError, districts.DistrictError, tiger.TigerError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc

    problems = districts.check(payload, towns)
    if problems:
        for problem in problems:
            typer.secho(problem, fg=typer.colors.RED)
        typer.secho("Nothing written.", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    store.write_districts(payload, boundaries)
    for chamber in districts.CHAMBERS:
        rows = payload["chambers"][chamber]
        split = sum(
            1
            for towns_in in districts.districts_by_town(payload)[chamber].values()
            if len(towns_in) > 1
        )
        typer.secho(
            f"{chamber.title()}: {len(rows)} districts, {split} towns split between districts.",
            bold=True,
        )
    typer.secho(f"Wrote {store.districts_path} ({payload['vintage']} districts).", bold=True)


@app.command()
def discover(
    scope: Annotated[
        str,
        typer.Argument(
            help='Geographic or thematic scope, e.g. "Washington County, Maine" '
            'or "tribal media across Maine".'
        ),
    ],
    target: Annotated[int, typer.Option("--target", "-n", min=1, max=50)] = 12,
    sweeps: Annotated[int, typer.Option("--sweeps", min=1, max=5)] = 2,
    auto_approve: Annotated[
        bool,
        typer.Option(
            "--auto-approve",
            help="Skip human review. For dry runs only - promoted rows are marked "
            "as machine-approved, not verified.",
        ),
    ] = False,
) -> None:
    """Run a discovery sweep, then stop for review."""
    configure_logging()
    settings.require_anthropic_key()

    if auto_approve:
        typer.secho(
            "--auto-approve: candidates will be promoted without human review.",
            fg=typer.colors.YELLOW,
        )

    agent = EcosystemAgent(JsonlRepository())
    outcome = asyncio.run(
        agent.discover(scope, target_count=target, max_sweeps=sweeps, auto_approve=auto_approve)
    )
    _echo_outcome(outcome)


@app.command()
def review(
    reviewer: Annotated[
        str, typer.Option("--reviewer", help="Your name, recorded against each decision.")
    ] = "",
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 25,
) -> None:
    """Walk through staged candidates and approve or reject each one."""
    configure_logging()
    repository = JsonlRepository()
    pending = repository.pending_candidates(limit)

    if not pending:
        typer.echo("Nothing awaiting review.")
        return

    who = reviewer or typer.prompt("Your name (recorded with each decision)")

    decisions: list[ReviewDecision] = []
    threads: set[str] = set()

    for index, staged in enumerate(pending, start=1):
        candidate = staged.candidate
        typer.echo("")
        typer.secho(f"[{index}/{len(pending)}] {candidate.name}", bold=True)
        typer.echo(f"  medium      {candidate.likely_medium.value}")
        typer.echo(f"  url         {candidate.website_url or '-'}")
        typer.echo(f"  base        {candidate.home_town or '-'}")
        typer.echo(f"  confidence  {candidate.confidence:.2f}")
        typer.echo(f"  rationale   {candidate.why_relevant}")
        for item in candidate.evidence[:4]:
            typer.echo(f"  evidence    {item.url}")
            if item.excerpt:
                typer.echo(f'              "{item.excerpt[:160]}"')

        if staged.enriched is not None:
            enriched = staged.enriched
            typer.echo(f"  status      {enriched.status.value}")
            typer.echo(
                f"  ownership   {enriched.ownership_name or '-'} ({enriched.ownership_type.value})"
            )
            if enriched.coverage:
                towns = ", ".join(
                    f"{claim.municipality_name}[{claim.coverage_type.value}]"
                    for claim in enriched.coverage[:8]
                )
                typer.echo(f"  covers      {towns}")
            if enriched.unresolved:
                typer.secho(
                    f"  unresolved  {'; '.join(enriched.unresolved[:4])}",
                    fg=typer.colors.YELLOW,
                )

        choice = typer.prompt("  approve? [y/n/s=skip]", default="s").strip().lower()
        if choice.startswith("s"):
            continue
        note = typer.prompt("  note (optional)", default="").strip() or None
        decisions.append(
            ReviewDecision(
                dedupe_key=staged.dedupe_key,
                approved=choice.startswith("y"),
                reviewer=who,
                note=note,
            )
        )
        run = repository.get_run(staged.run_id)
        if run is not None and run.thread_id:
            threads.add(run.thread_id)

    if not decisions:
        typer.echo("\nNo decisions recorded.")
        return

    approved = sum(1 for d in decisions if d.approved)
    typer.echo("")
    typer.secho(f"{approved} approved, {len(decisions) - approved} rejected.", bold=True)

    # Resuming lets the paused graph finish and close out its run record.
    agent = EcosystemAgent(repository)
    for thread_id in sorted(threads):
        try:
            outcome = asyncio.run(agent.resume(thread_id, decisions))
            typer.echo(f"resumed {thread_id}: {outcome.status}")
        except Exception as exc:
            # Decisions are already durably recorded, so a resume failure is
            # recoverable rather than data loss.
            typer.secho(
                f"could not resume {thread_id}: {type(exc).__name__}: {exc}",
                fg=typer.colors.YELLOW,
            )
            typer.echo("Decisions were saved; retry with: python main.py status <thread>")


@app.command()
def runs(limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20) -> None:
    """List recent collection runs with their cost."""
    configure_logging()
    records = JsonlRepository().recent_runs(limit)
    if not records:
        typer.echo("No runs recorded yet.")
        return

    typer.secho(
        f"{'started':20} {'type':12} {'status':16} {'cand':>5} {'cost':>9}  scope",
        bold=True,
    )
    total = 0.0
    for record in records:
        total += record.cost_usd
        scope = str(record.parameters.get("scope", ""))[:40]
        typer.echo(
            f"{record.started_at:%Y-%m-%d %H:%M}     "
            f"{record.run_type.value:12} {record.status.value:16} "
            f"{record.candidates_found:>5} ${record.cost_usd:>8.4f}  {scope}"
        )
    typer.echo("")
    typer.secho(f"total across {len(records)} run(s): ${total:.4f}", bold=True)


@app.command()
def status(
    thread_id: Annotated[str, typer.Argument(help="Thread id from a discover run.")],
) -> None:
    """Show the checkpointed state of a run without advancing it.

    Note: with the default in-memory checkpointer this only works within a
    single process. Configure the Postgres checkpointer for cross-process
    inspection - see src/agent/graph.py::postgres_checkpointer.
    """
    configure_logging()
    agent = EcosystemAgent(JsonlRepository())
    typer.echo(json.dumps(agent.status(thread_id), indent=2, default=str))


@app.command()
def pending(limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 50) -> None:
    """List staged candidates awaiting review, without prompting for decisions."""
    configure_logging()
    staged_items = JsonlRepository().pending_candidates(limit)
    if not staged_items:
        typer.echo("Nothing awaiting review.")
        return
    for staged in staged_items:
        candidate = staged.candidate
        enriched_marker = "+" if staged.enriched else " "
        typer.echo(
            f"{enriched_marker} {candidate.confidence:.2f}  "
            f"{candidate.likely_medium.value:16} {candidate.name[:48]:48} "
            f"{candidate.website_url or ''}"
        )
    typer.echo(f"\n{len(staged_items)} pending  ('+' = enrichment attached)")


@arcgis_app.command("inspect")
def arcgis_inspect(
    layer: Annotated[
        str | None, typer.Argument(help="Layer key to inspect. Omit for all configured layers.")
    ] = None,
    sample: Annotated[int, typer.Option("--sample", min=0, max=5)] = 1,
) -> None:
    """Report what is actually in the configured ArcGIS layers.

    Deliberately schema-independent: it asks each layer to describe itself
    rather than assuming columns. This is what turns "we do not know what is in
    those layers" into the field map that MNEM_ARCGIS_FIELD_MAP needs.
    """
    configure_logging()
    from src.tools import arcgis_online

    if not arcgis_online.is_configured():
        typer.secho(
            "No ArcGIS credential. Set MNEM_ARCGIS_API_KEY, or MNEM_ARCGIS_CLIENT_ID "
            "and MNEM_ARCGIS_CLIENT_SECRET.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=1)

    configured = settings.arcgis_feature_services
    if not configured:
        typer.secho(
            "MNEM_ARCGIS_FEATURE_SERVICES is empty; nothing to inspect.", fg=typer.colors.RED
        )
        raise typer.Exit(code=1)

    keys = [layer] if layer else sorted(configured)
    for key in keys:
        typer.secho(f"\n{key}", bold=True)
        typer.echo(f"  url        {configured.get(key, '(not configured)')}")
        try:
            meta = arcgis_online.describe_layer_raw(key)
        except Exception as exc:
            typer.secho(f"  FAILED: {exc}", fg=typer.colors.RED)
            continue

        typer.echo(f"  name       {meta.get('name')}")
        typer.echo(f"  geometry   {meta.get('geometryType') or 'none (table)'}")

        fields = meta.get("fields", [])
        typer.echo(f"  fields     {len(fields)}")
        for f in fields:
            typer.echo(
                f"    {f.get('name'):30} {f.get('type', '').replace('esriFieldType', ''):12}"
            )

        if sample:
            rows = arcgis_online.fetch_all_rows(key, page_size=sample, max_rows=sample)
            for row in rows[:sample]:
                typer.echo(f"  sample     {json.dumps(row, default=str)[:400]}")

    typer.secho(
        "\nMap these column names onto ours with MNEM_ARCGIS_FIELD_MAP, then set "
        "MNEM_READ_SOURCE=arcgis.",
        fg=typer.colors.GREEN,
    )


# --- news ---------------------------------------------------------------------


def _news_store():
    from src.news.store import NewsStore

    return NewsStore()


def _require_geo() -> None:
    if not GeoStore().is_ingested():
        typer.secho("No boundary set. Run: python main.py geo fetch", fg=typer.colors.RED)
        raise typer.Exit(code=1)


@news_app.command("ingest")
def news_ingest(
    days: Annotated[
        int | None,
        typer.Option("--days", min=1, max=90, help="Days the window keeps; default 31."),
    ] = None,
    full: Annotated[
        bool, typer.Option("--full", help="Re-fetch the whole window, not just the newest days.")
    ] = False,
) -> None:
    """Add the newest Maine stories from Media Cloud to the rolling window (free)."""
    configure_logging()
    from src.news import pipeline
    from src.sources import mediacloud

    if not mediacloud.is_configured():
        typer.secho("MNEM_MEDIACLOUD_API_KEY is not set.", fg=typer.colors.RED)
        raise typer.Exit(code=1)
    typer.echo("Listing stories (Media Cloud allows ~2 requests/minute; pages are 1000)...")
    summary = pipeline.ingest(_news_store(), days=days, full=full)
    window = summary["window"]
    fetched = summary["fetched"]
    got = (
        f"Fetched {fetched[0]} to {fetched[1]}: {summary['added']} new stories"
        if fetched
        else f"Nothing new: complete days are fetched through {window['fetched_through']}"
    )
    typer.secho(
        f"Window {window['start']} to {window['end']} ({window['days']} days). {got}; "
        f"{summary['pruned']} older than the window removed.",
        bold=True,
    )
    if summary["skipped_non_maine"]:
        typer.echo(f"  skipped out-of-state outlets: {summary['skipped_non_maine']}")


@news_app.command("fetch-text")
def news_fetch_text(
    retry_failed: Annotated[
        bool, typer.Option("--retry-failed", help="Retry pages that failed last time.")
    ] = False,
    limit: Annotated[int | None, typer.Option("--limit", min=1)] = None,
) -> None:
    """Fetch and extract article text from each story's URL (robots.txt honoured)."""
    configure_logging()
    from src.news import pipeline

    store = _news_store()
    pending = len(store.stories_needing_text())
    typer.echo(f"{pending} stories need text.")
    if not settings.contact_email:
        typer.secho(
            "  Tip: set MNEM_CONTACT_EMAIL so publishers can reach whoever runs this crawler.",
            fg=typer.colors.YELLOW,
        )
    counts = pipeline.fetch_text(store, retry_failed=retry_failed, limit=limit)
    typer.secho(f"text results: {counts or 'nothing to do'}", bold=True)


@news_app.command("dedup")
def news_dedup() -> None:
    """Merge copies of the same story (URL, headline, article body)."""
    configure_logging()
    from src.news import pipeline

    result = pipeline.group(_news_store())
    typer.secho(
        f"{result['stories']} stories -> {result['groups']} distinct stories "
        f"(merged by url: {result.get('url', 0)}, headline: {result.get('title', 0)}, "
        f"text: {result.get('text', 0)})",
        bold=True,
    )


@news_app.command("run")
def news_run(
    days: Annotated[int | None, typer.Option("--days", min=1, max=90)] = None,
    full: Annotated[bool, typer.Option("--full")] = False,
) -> None:
    """Ingest, fetch text, and dedup. Everything except the paid geotag step."""
    news_ingest(days=days, full=full)
    news_fetch_text(retry_failed=False, limit=None)
    news_dedup()
    typer.echo("\nNext: python main.py news geotag --sample 20, then python main.py news geotag")


def _run_tagger(
    tagger: StoryTagger,
    *,
    noun: str,
    sample: int | None,
    estimate_only: bool,
    yes: bool,
    resume: bool,
) -> None:
    """Estimate, confirm, then tag: shared by ``news geotag`` and ``news topics``.

    Both draw on one spend ledger and one monthly cap (MNEM_NEWS_GEOTAG_COST_CEILING_USD).
    """
    store = tagger.store
    pending_batch = tagger.pending_batch()
    if resume or pending_batch:
        if not pending_batch:
            typer.echo("No batch is pending.")
            raise typer.Exit()
        typer.echo(f"Waiting on batch {pending_batch['id']} ...")
        outcomes = tagger.wait_and_collect(
            on_poll=lambda b: typer.echo(
                f"  {b.processing_status}: {b.request_counts.succeeded} done, "
                f"{b.request_counts.processing} processing"
            )
        )
        typer.secho(f"collected: {outcomes}", bold=True)
        typer.echo(f"spent this month: ${store.spent_this_month():.2f}")
        # --resume asks only for the earlier batch. A batch found waiting is a
        # run that failed before collecting it; the stories that arrived since
        # are tagged now, rather than waiting a whole day for the next run.
        if resume:
            return

    requests = tagger.prepare(limit=sample)
    if not requests:
        typer.echo(f"Nothing needs {noun}.")
        return

    est = tagger.estimate(requests, batch=sample is None)
    ceiling = settings.news_geotag_cost_ceiling_usd
    spent = store.spent_this_month()
    typer.echo(
        f"{est['requests']} stories ({est['headline_only']} headline-only) for {noun} with "
        f"{est['model']} at {est['effort']} effort, "
        f"{'batch (half price)' if est['batch'] else 'direct'}:"
    )
    typer.secho(
        f"  estimated ${est['low_usd']:.2f} - ${est['high_usd']:.2f} "
        f"({est['output_basis']}; system prompt {est['system_tokens']} tokens)",
        bold=True,
    )
    typer.echo(f"  spent this month ${spent:.2f} of the ${ceiling:.2f} monthly cap")
    if estimate_only:
        return

    if sample is not None:
        if spent + est["high_usd"] > ceiling:
            typer.secho("The sample's high estimate would pass the cap.", fg=typer.colors.RED)
            raise typer.Exit(code=1)
        if not yes and not typer.confirm("Proceed?"):
            raise typer.Exit()
        outcomes = tagger.run_direct(requests)
        typer.secho(f"sample: {outcomes}", bold=True)
        typer.echo(f"spent this month: ${store.spent_this_month():.2f}")
        typer.echo("Inspect with: python main.py news status --places")
        return

    # Batches in chunks, each sized so its worst case fits what is left of the
    # cap. Spend is re-read from recorded usage after every chunk, so the cap
    # holds against actual cost rather than the estimate.
    if not yes and not typer.confirm(f"Proceed, spending at most ${ceiling - spent:.2f}?"):
        raise typer.Exit()

    def report(b: object) -> None:
        counts = b.request_counts  # type: ignore[attr-defined]
        typer.echo(
            f"  {b.processing_status}: {counts.succeeded} done, "  # type: ignore[attr-defined]
            f"{counts.processing} processing"
        )

    while requests:
        spent = store.spent_this_month()
        chunk = tagger.fit_to_budget(requests, ceiling - spent)
        if not chunk:
            typer.secho(
                f"Stopping: ${spent:.2f} spent, and the next story's worst case would pass the "
                f"${ceiling:.2f} monthly cap. {len(requests)} stories remain without {noun}.",
                fg=typer.colors.YELLOW,
            )
            break
        typer.echo("Warming the prompt cache with one story first...")
        tagger.warm_cache(chunk[0])
        chunk = chunk[1:]
        if chunk:
            batch_id = tagger.submit_batch(chunk)
            typer.echo(
                f"Submitted batch {batch_id} ({len(chunk)} of {len(requests)} remaining). "
                "Waiting; Ctrl-C is safe, resume with --resume."
            )
            outcomes = tagger.wait_and_collect(on_poll=report)
            hits = tagger.cache_hit_share(batch_id)
            typer.secho(
                f"collected: {outcomes}; read the cache on "
                f"{'?' if hits is None else f'{hits:.0%}'} of requests; "
                f"spent this month ${store.spent_this_month():.2f}",
                bold=True,
            )
        requests = tagger.prepare()


@news_app.command("geotag")
def news_geotag(
    sample: Annotated[
        int | None,
        typer.Option("--sample", min=1, max=200, help="Tag N stories directly, to check quality."),
    ] = None,
    estimate_only: Annotated[
        bool, typer.Option("--estimate", help="Print the cost estimate and stop.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Skip the spend confirmation.")] = False,
    resume: Annotated[
        bool, typer.Option("--resume", help="Collect a batch submitted earlier.")
    ] = False,
) -> None:
    """Tag each distinct story with its Maine places and topics (Claude, paid)."""
    configure_logging()
    _require_geo()
    from src.news.geotag import Geotagger

    store = _news_store()
    tagger = Geotagger(store, GeoStore().read_municipalities())
    _run_tagger(
        tagger,
        noun="places and topics",
        sample=sample,
        estimate_only=estimate_only,
        yes=yes,
        resume=resume,
    )
    backlog = len(store.groups_needing_topics())
    if backlog:
        typer.echo(
            f"\n{backlog} stories were geotagged before topics existed: "
            "run `python main.py news topics` to classify them."
        )


@news_app.command("topics")
def news_topics(
    sample: Annotated[
        int | None,
        typer.Option("--sample", min=1, max=200, help="Classify N stories directly first."),
    ] = None,
    estimate_only: Annotated[
        bool, typer.Option("--estimate", help="Print the cost estimate and stop.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Skip the spend confirmation.")] = False,
    resume: Annotated[
        bool, typer.Option("--resume", help="Collect a batch submitted earlier.")
    ] = False,
) -> None:
    """Classify already-geotagged stories by topic (Claude, paid). New stories
    get topics from `news geotag` itself; this backfills the ones before them."""
    configure_logging()
    from src.news.topics import TopicTagger

    _run_tagger(
        TopicTagger(_news_store()),
        noun="topics",
        sample=sample,
        estimate_only=estimate_only,
        yes=yes,
        resume=resume,
    )


@news_app.command("update")
def news_update(
    yes: Annotated[
        bool, typer.Option("--yes", help="Tag without asking (for schedulers).")
    ] = False,
    snapshot: Annotated[
        bool, typer.Option("--snapshot/--no-snapshot", help="Write the deploy snapshot after.")
    ] = True,
) -> None:
    """The daily cycle: add the newest stories, tag them, refresh the snapshot.

    Only new stories are fetched and tagged, so a day's run costs about a
    day's worth of stories. Tagging stops before the monthly cap.
    """
    news_run(days=None, full=False)
    typer.echo("")
    news_geotag(sample=None, estimate_only=False, yes=yes, resume=False)
    if snapshot:
        typer.echo("")
        news_snapshot(out="deploy/snapshot")


@news_app.command("snapshot")
def news_snapshot(
    out: Annotated[
        str, typer.Option("--out", help="Directory to write the deploy snapshot to.")
    ] = "deploy/snapshot",
) -> None:
    """Write the text-free data a deployed API serves: news database and boundaries.

    The local database holds publishers' article text, which is never
    republished. The snapshot keeps everything the API reads - stories,
    groups, tags, counts - and nulls every article body before it leaves
    this machine.
    """
    import shutil
    import sqlite3
    from pathlib import Path

    from src.news.store import NewsStore

    target = Path(out)
    (target / "geo").mkdir(parents=True, exist_ok=True)
    store = NewsStore()
    snapshot_db = target / "news.db"
    snapshot_db.unlink(missing_ok=True)

    source = sqlite3.connect(store.path)
    dest = sqlite3.connect(snapshot_db)
    with dest:
        source.backup(dest)
    source.close()
    dest.execute("UPDATE article_texts SET text = NULL")
    dest.commit()
    dest.execute("VACUUM")
    remaining = dest.execute(
        "SELECT COUNT(*) FROM article_texts WHERE text IS NOT NULL"
    ).fetchone()[0]
    dest.close()
    if remaining:
        snapshot_db.unlink()
        typer.secho("Article text survived the strip; snapshot deleted.", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    geo = GeoStore()
    copied = 0
    for path in geo.directory.iterdir():
        if path.suffix in {".json", ".geojson"}:
            shutil.copy2(path, target / "geo" / path.name)
            copied += 1
    size_mb = snapshot_db.stat().st_size / 1_000_000
    typer.secho(
        f"Wrote {snapshot_db} ({size_mb:.1f} MB, no article text) and {copied} geo files.",
        bold=True,
    )


@news_app.command("export")
def news_export(
    out: Annotated[
        str, typer.Option("--out", help="Directory to write the CSV files to.")
    ] = "data/news/export",
) -> None:
    """Write stories, their places and every outlet copy as CSV (no article text)."""
    _require_geo()
    from pathlib import Path

    from src.news.export import export_csv

    counts = export_csv(_news_store(), Path(out), GeoStore().read_municipalities())
    for name, rows in counts.items():
        typer.echo(f"  {Path(out) / name}  {rows:,} rows")


@news_app.command("archive")
def news_archive(
    out: Annotated[
        str, typer.Option("--out", help="The clone of the private articles repo to write into.")
    ] = ".archive",
) -> None:
    """Write every article, with its text, into the private research archive."""
    _require_geo()
    from pathlib import Path

    from src.news.archive import write_archive

    totals = write_archive(_news_store(), Path(out), GeoStore().read_municipalities())
    typer.echo(
        f"Archive {out}: {totals['articles']:,} articles ({totals['with_text']:,} with text), "
        f"{totals['days']} days, {totals['first_day']} to {totals['last_day']}; "
        f"rewrote the window's {totals['window_days']} days."
    )


@news_app.command("scrape-sites")
def news_scrape_sites(
    sites_csv: Annotated[
        str, typer.Argument(help="CSV of outlets, with 'outlet' and 'website' columns.")
    ],
    since: Annotated[str, typer.Option("--since", help="First publication day, YYYY-MM-DD.")],
    until: Annotated[
        str | None, typer.Option("--until", help="Last publication day; default today.")
    ] = None,
    out: Annotated[
        str, typer.Option("--out", help="Where to write articles.jsonl and sites.csv.")
    ] = "data/news/scraped",
) -> None:
    """Collect a period's articles from outlets' own websites, honouring robots.txt.

    For outlets Media Cloud does not collect. The articles, text included, stay
    under data/news/, which is never committed.
    """
    import csv
    import datetime as dt
    from pathlib import Path

    from src.sources.sites import scrape_sites, sites_from_rows

    first = dt.date.fromisoformat(since)
    last = dt.date.fromisoformat(until) if until else dt.date.today()
    with Path(sites_csv).open(encoding="utf-8-sig", newline="") as handle:
        sites = sites_from_rows(csv.DictReader(handle))
    folder = Path(out) / f"{first}_to_{last}"
    folder.mkdir(parents=True, exist_ok=True)
    typer.echo(f"{len(sites)} sites, articles published {first} to {last}, into {folder}")

    done = 0
    with (folder / "articles.partial.jsonl").open("w", encoding="utf-8") as partial:

        def on_site(report: Any, found: list[dict[str, Any]]) -> None:
            nonlocal done
            done += 1
            for article in found:
                partial.write(json.dumps(article, ensure_ascii=False) + "\n")
            partial.flush()
            typer.echo(
                f"[{done}/{len(sites)}] {report.site}: {report.status}, {report.kept} kept"
                + (f" ({report.note})" if report.note else ""),
            )

        reports, articles = asyncio.run(scrape_sites(sites, first, last, on_site=on_site))

    with (folder / "articles.jsonl").open("w", encoding="utf-8") as handle:
        for article in sorted(articles, key=lambda a: (a["site"], a["published"], a["url"])):
            handle.write(json.dumps(article, ensure_ascii=False) + "\n")
    (folder / "articles.partial.jsonl").unlink()
    rows = [report.as_row() for report in sorted(reports, key=lambda r: r.site)]
    with (folder / "sites.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with_articles = sum(1 for report in reports if report.kept)
    typer.echo(
        f"{len(articles):,} articles from {with_articles} of {len(sites)} sites; "
        f"see {folder / 'sites.csv'}",
    )


@news_app.command("status")
def news_status(
    places: Annotated[
        bool, typer.Option("--places", help="Also list recently tagged stories.")
    ] = False,
) -> None:
    """Where the pipeline stands, and what needs a human look."""
    from src.news import query

    store = _news_store()
    info = query.summary(store)
    typer.echo(json.dumps({k: v for k, v in info.items() if k != "caveat"}, indent=2))
    if places:
        groups = {g["group_id"]: g for g in store.groups()}
        tags: dict[str, list[str]] = {}
        for tag in store.geotags():
            tags.setdefault(tag["group_id"], []).append(f"{tag['name']} [{tag['role']}]")
        for group_id, run in list(store.geotag_runs().items())[-40:]:
            group = groups.get(group_id)
            if not group:
                continue
            typer.echo(f"\n{group['canonical']['title'][:100]}")
            places = ", ".join(tags.get(group_id, [])) or "-"
            typer.echo(f"  {run['scope']} | {run['input_basis']} | {places}")


@app.command()
def serve(
    reload: Annotated[bool, typer.Option("--reload", help="Restart on code changes.")] = False,
) -> None:
    """Run the read API that the map interface talks to."""
    import uvicorn

    configure_logging()
    typer.echo(f"Serving on http://{settings.api_host}:{settings.api_port}")
    typer.echo(f"CORS allows: {', '.join(settings.api_cors_origins)}")
    if not GeoStore().is_ingested():
        typer.secho(
            "No boundary set ingested - /boundaries will 503. Run: python main.py geo fetch",
            fg=typer.colors.YELLOW,
        )
    uvicorn.run(
        "src.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=reload,
        log_config=None,  # our structlog configuration owns logging
    )


if __name__ == "__main__":
    app()
