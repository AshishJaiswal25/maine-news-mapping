"""Graph state.

Two schemas: ``EcosystemState`` for the main graph, and ``EnrichOneState`` for
the per-candidate enrichment node that runs fanned out over ``Send``.

Accumulating channels use ``operator.add`` so concurrent enrichment branches
merge instead of overwriting each other - the default channel behaviour is
last-write-wins, which would silently discard all but one branch's results.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from src.agent.schemas import DiscoveredOutlet, EnrichedOutlet, ReviewDecision


class EcosystemState(TypedDict, total=False):
    """State threaded through the collection graph."""

    # --- Inputs -------------------------------------------------------------
    # Free-text geographic or thematic scope, e.g. "Washington County, Maine"
    # or "tribal media across Maine".
    scope: str
    target_count: int
    # Skip the human review interrupt. Only for tests and dry runs; a real run
    # must not write to the registry unreviewed.
    auto_approve: bool
    max_sweeps: int

    # --- Run bookkeeping ----------------------------------------------------
    run_id: str
    thread_id: str
    status: str
    error: str | None

    # --- Discovery ----------------------------------------------------------
    known_keys: list[str]
    # Every candidate seen this run, accumulated across sweeps. Reporting only.
    discovered: Annotated[list[DiscoveredOutlet], operator.add]
    # The current sweep's raw output, overwritten each sweep. Dedupe reads this
    # rather than `discovered`, which cannot be sliced back into per-sweep
    # chunks once the reducer has merged it.
    sweep_candidates: list[DiscoveredOutlet]
    # Survivors of dedupe from the most recent sweep only; overwritten each
    # sweep so the enrichment fan-out does not re-process earlier candidates.
    fresh: list[DiscoveredOutlet]
    search_notes: str
    exhausted: bool
    sweeps: int

    # --- Enrichment ---------------------------------------------------------
    enriched: Annotated[list[EnrichedOutlet], operator.add]
    # Keys whose enrichment failed, kept so they can be retried or reviewed
    # without their absence looking like a discovery miss.
    enrichment_failures: Annotated[list[str], operator.add]

    # --- Review -------------------------------------------------------------
    review_decisions: list[ReviewDecision]

    # --- Observability ------------------------------------------------------
    usage: dict[str, Any]
    # Capabilities this run went without, e.g. Enterprise MCP unreachable.
    unavailable: list[str]


class EnrichOneState(TypedDict):
    """Payload handed to one fanned-out enrichment branch."""

    candidate: DiscoveredOutlet
    run_id: str


def initial_state(
    *,
    scope: str,
    target_count: int = 12,
    max_sweeps: int = 2,
    auto_approve: bool = False,
    known_keys: list[str] | None = None,
) -> EcosystemState:
    """Build a fully-populated starting state.

    Every accumulating channel is initialized explicitly. Leaving them unset
    makes the first reducer application depend on channel defaults, which is a
    subtle source of "why is this list None" failures mid-graph.
    """
    return EcosystemState(
        scope=scope,
        target_count=target_count,
        max_sweeps=max_sweeps,
        auto_approve=auto_approve,
        known_keys=known_keys or [],
        discovered=[],
        sweep_candidates=[],
        fresh=[],
        enriched=[],
        enrichment_failures=[],
        review_decisions=[],
        search_notes="",
        exhausted=False,
        sweeps=0,
        status="pending",
        error=None,
        usage={},
        unavailable=[],
    )
