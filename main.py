#!/usr/bin/env python3
"""Maine News Ecosystem Map - command line entry point.

    python main.py doctor                                  check configuration
    python main.py geo fetch                                ingest municipal boundaries
    python main.py geo resolve "Machias" "Rangeley"          name -> GEOID
    python main.py discover "Washington County, Maine"      run a sweep
    python main.py review                                   decide on candidates
    python main.py runs                                     recent runs and cost
    python main.py status <thread-id>                        inspect a paused run

A discovery sweep stops at a human review step by design. Nothing enters the
registry until a person approves it - see src/agent/nodes.py::review.
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated

import typer

from src.agent.agent import EcosystemAgent, RunOutcome
from src.agent.repository import JsonlRepository
from src.agent.schemas import ReviewDecision
from src.geo import Gazetteer, GeoStore, tiger
from src.geo.store import GeoNotIngestedError
from src.utils.config import settings
from src.utils.logger import configure_logging, get_logger, log_path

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

    # ArcGIS Enterprise: publishing and the MCP catalog are separately optional.
    from src.tools import arcgis_mcp

    if arcgis_mcp.is_configured():
        typer.secho("  arcgis mcp         configured", fg=typer.colors.GREEN)
        try:
            arcgis_mcp.generate_token(expiration_minutes=5)
            typer.secho("  arcgis token       minted OK", fg=typer.colors.GREEN)
        except Exception as exc:
            typer.secho(f"  arcgis token       FAILED: {exc}", fg=typer.colors.RED)
            warnings.append(
                "Enterprise MCP is configured but a token could not be minted; "
                "geocoding and feature queries will be unavailable."
            )
    else:
        typer.secho("  arcgis mcp         not configured", fg=typer.colors.YELLOW)
        warnings.append(
            "MNEM_ARCGIS_MCP_URL / MNEM_ARCGIS_PORTAL_URL are unset. Sweeps will run, "
            "but town names will be left unresolved and nothing can be published."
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
    except tiger.TigerError as exc:
        typer.secho(f"\nfetch failed: {exc}", fg=typer.colors.RED)
        raise typer.Exit(code=1) from exc

    manifest = store.write(
        municipalities,
        geometries,
        vintage=str(vintage or "current"),
        simplify_offset=simplify,
        source=tiger.SERVICE_URL,
    )

    counts: dict[str, int] = {}
    for municipality in municipalities:
        counts[municipality.muni_type.value] = counts.get(municipality.muni_type.value, 0) + 1

    typer.echo("")
    typer.secho(
        f"Wrote {manifest.municipality_count} municipalities to {store.directory}", bold=True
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


if __name__ == "__main__":
    app()
