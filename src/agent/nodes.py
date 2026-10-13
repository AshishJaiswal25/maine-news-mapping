"""Graph node implementations.

Each node is a plain async function taking state and returning a partial state
update. Nodes hold no mutable module state; the repository and usage tracker
arrive through a ``NodeContext`` bound at graph-construction time, so the graph
can be built against an in-memory repository in tests and PostGIS in
production without changing any node.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langgraph.types import Send, interrupt

from src.agent import executor
from src.agent.memory import DedupeIndex
from src.agent.repository import Repository
from src.agent.schemas import DiscoveryResult, EnrichedOutlet, ReviewDecision
from src.agent.state import EcosystemState, EnrichOneState
from src.models.llm_client import BudgetExceededError, UsageTracker, build_chat_model
from src.prompts import (
    DISCOVERY_SYSTEM,
    ENRICHMENT_SYSTEM,
    discovery_task,
    enrichment_task,
    review_summary,
)
from src.tools import build_tool_bundle
from src.utils.config import Effort, settings
from src.utils.logger import bind_run, get_logger
from src.vocab import RunStatus, RunType

log = get_logger(__name__)

EXTRACT_DISCOVERY = (
    "Now report every candidate you found, as structured data. Include only "
    "candidates you can support with a source you actually consulted. If a lead "
    "did not check out, leave it out and say so in search_notes."
)

EXTRACT_ENRICHMENT = (
    "Now report the outlet's full record as structured data. Leave unsupported "
    "fields unset and list them in unresolved, with what you looked at. Do not "
    "fill a field to avoid leaving it blank."
)


@dataclass
class NodeContext:
    """Dependencies shared by every node in one graph instance."""

    repository: Repository
    tracker: UsageTracker

    def __post_init__(self) -> None:
        # Built once per run rather than per node call: constructing a client
        # per call would discard connection pooling for no benefit.
        self.discovery_model = build_chat_model(effort=settings.llm_effort)
        # Enrichment reads a handful of known pages and fills a fixed schema -
        # a narrower job than open-ended discovery, so it does not need the
        # same reasoning depth.
        self.enrichment_model = build_chat_model(
            effort=Effort.MEDIUM if settings.llm_effort == Effort.HIGH else settings.llm_effort
        )


def build_nodes(ctx: NodeContext) -> dict[str, Any]:
    """Return the node callables, closed over ``ctx``."""

    async def plan(state: EcosystemState) -> dict[str, Any]:
        """Open the run and load what is already known."""
        known = ctx.repository.known_dedupe_keys()
        run_id = ctx.repository.start_run(
            RunType.DISCOVERY,
            settings.llm_model,
            parameters={
                "scope": state["scope"],
                "target_count": state.get("target_count", 12),
                "max_sweeps": state.get("max_sweeps", 2),
            },
            thread_id=state.get("thread_id"),
        )
        bind_run(run_id, scope=state["scope"])
        log.info("plan.ready", known_keys=len(known))
        return {
            "run_id": run_id,
            "known_keys": sorted(known),
            "status": RunStatus.RUNNING.value,
        }

    async def discover(state: EcosystemState) -> dict[str, Any]:
        """One discovery sweep: research, then extract candidates."""
        bundle = await build_tool_bundle("discovery")
        sweep = state.get("sweeps", 0) + 1

        task = discovery_task(
            scope=state["scope"],
            known_names=state.get("known_keys", []),
            previous_notes=state.get("search_notes", ""),
            target_count=state.get("target_count", 12),
        )

        try:
            history = await executor.gather(
                ctx.discovery_model,
                tools=bundle.all_tools,
                system=DISCOVERY_SYSTEM,
                task=task,
                tracker=ctx.tracker,
            )
            result = await executor.extract(
                ctx.discovery_model,
                DiscoveryResult,
                history=history,
                instruction=EXTRACT_DISCOVERY,
                tracker=ctx.tracker,
                tools=bundle.all_tools,
            )
        except BudgetExceededError as exc:
            log.warning("discover.budget_exceeded", sweep=sweep, spent=exc.spent)
            return {
                "sweeps": sweep,
                "exhausted": True,
                "status": RunStatus.ABORTED_BUDGET.value,
                "error": str(exc),
                "unavailable": bundle.unavailable,
            }

        log.info(
            "discover.sweep_done",
            sweep=sweep,
            found=len(result.outlets),
            exhausted=result.exhausted,
            cost_usd=round(ctx.tracker.cost_usd, 4),
        )
        return {
            "discovered": result.outlets,
            "sweep_candidates": result.outlets,
            "search_notes": result.search_notes,
            "exhausted": result.exhausted,
            "sweeps": sweep,
            "unavailable": bundle.unavailable,
        }

    async def dedupe(state: EcosystemState) -> dict[str, Any]:
        """Drop repeats before they cost an enrichment call.

        Reads ``sweep_candidates`` (this sweep only), not ``discovered``, which
        the reducer has already merged across sweeps. Keys registered here flow
        back into ``known_keys``, so the next sweep sees them as known.
        """
        index = DedupeIndex(state.get("known_keys", []))
        candidates = state.get("sweep_candidates", [])
        fresh, duplicates = index.filter_new(candidates)

        for candidate, matched in duplicates:
            log.debug("dedupe.dropped", name=candidate.name, matched=matched)

        staged = ctx.repository.stage_candidates(state["run_id"], fresh)
        log.info(
            "dedupe.done",
            considered=len(candidates),
            fresh=len(fresh),
            duplicates=len(duplicates),
            staged=staged,
        )
        return {"fresh": fresh, "known_keys": sorted(index.keys)}

    async def enrich_one(payload: EnrichOneState) -> dict[str, Any]:
        """Establish the full record for one candidate.

        Runs fanned out, one branch per candidate. A branch that fails records
        the key and returns cleanly, so one unreachable website cannot lose the
        whole sweep's work.
        """
        candidate = payload["candidate"]
        bundle = await build_tool_bundle("enrichment")

        try:
            history = await executor.gather(
                ctx.enrichment_model,
                tools=bundle.all_tools,
                system=ENRICHMENT_SYSTEM,
                task=enrichment_task(candidate),
                tracker=ctx.tracker,
            )
            enriched = await executor.extract(
                ctx.enrichment_model,
                EnrichedOutlet,
                history=history,
                instruction=EXTRACT_ENRICHMENT,
                tracker=ctx.tracker,
                tools=bundle.all_tools,
            )
        except BudgetExceededError:
            log.warning("enrich.budget_exceeded", candidate=candidate.name)
            return {"enrichment_failures": [candidate.dedupe_key]}
        except Exception as exc:
            log.warning(
                "enrich.failed",
                candidate=candidate.name,
                error=f"{type(exc).__name__}: {exc}",
            )
            return {"enrichment_failures": [candidate.dedupe_key]}

        ctx.repository.attach_enrichment(candidate.dedupe_key, enriched)
        log.info(
            "enrich.done",
            candidate=candidate.name,
            status=enriched.status.value,
            coverage_claims=len(enriched.coverage),
            confidence=enriched.confidence,
            unresolved=len(enriched.unresolved),
        )
        return {"enriched": [enriched]}

    async def review(state: EcosystemState) -> dict[str, Any]:
        """Pause for a human decision on each staged candidate.

        The agent never promotes into the registry on its own. Discovery is the
        step most prone to confident errors - defunct papers, aggregators read
        as newsrooms, one outlet under two names - and a bad row propagates into
        every map built on top of it.
        """
        pending = ctx.repository.pending_candidates()
        if not pending:
            log.info("review.nothing_pending")
            return {"review_decisions": []}

        if state.get("auto_approve"):
            # Dry-run path only. Recorded as machine-approved so these rows are
            # distinguishable from human-reviewed ones later.
            decisions = [
                ReviewDecision(
                    dedupe_key=staged.dedupe_key,
                    approved=True,
                    reviewer="auto-approve",
                    note="auto_approve enabled; not human reviewed",
                )
                for staged in pending
            ]
            for decision in decisions:
                ctx.repository.record_review(decision)
            log.warning("review.auto_approved", count=len(decisions))
            return {"review_decisions": decisions}

        # Suspends the graph. The checkpointer persists state, so the process
        # may exit here and resume later with Command(resume=...).
        raw = interrupt(
            {
                "kind": "candidate_review",
                "run_id": state.get("run_id"),
                "summary": review_summary([staged.candidate for staged in pending]),
                "candidates": [
                    {
                        "dedupe_key": staged.dedupe_key,
                        "name": staged.candidate.name,
                        "website_url": staged.candidate.website_url,
                        "medium": staged.candidate.likely_medium.value,
                        "confidence": staged.candidate.confidence,
                        "evidence": [item.url for item in staged.candidate.evidence],
                        "enriched": (
                            staged.enriched.model_dump(mode="json") if staged.enriched else None
                        ),
                    }
                    for staged in pending
                ],
                "instructions": (
                    "Resume with a list of {dedupe_key, approved, reviewer, note} objects."
                ),
            }
        )

        decisions = [ReviewDecision.model_validate(item) for item in raw or []]
        for decision in decisions:
            ctx.repository.record_review(decision)
        log.info(
            "review.recorded",
            approved=sum(1 for d in decisions if d.approved),
            rejected=sum(1 for d in decisions if not d.approved),
        )
        return {"review_decisions": decisions}

    async def finalize(state: EcosystemState) -> dict[str, Any]:
        """Close the run and record what it cost."""
        usage = ctx.tracker.summary()
        aborted = state.get("status") == RunStatus.ABORTED_BUDGET.value
        status = RunStatus.ABORTED_BUDGET if aborted else RunStatus.SUCCEEDED

        ctx.repository.finish_run(
            state["run_id"],
            status,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            cost_usd=usage["cost_usd"],
            candidates_found=len(state.get("discovered", [])),
            error=state.get("error"),
        )
        log.info(
            "run.complete",
            status=status.value,
            discovered=len(state.get("discovered", [])),
            enriched=len(state.get("enriched", [])),
            failures=len(state.get("enrichment_failures", [])),
            cost_usd=usage["cost_usd"],
        )
        return {"status": status.value, "usage": usage}

    async def sweep_gate(state: EcosystemState) -> dict[str, Any]:
        """Fan-in anchor after enrichment.

        Exists because a conditional edge attached directly to a fanned-out
        node is evaluated per branch. Routing from a single pass-through node
        instead means the sweep-again decision is made once, against the merged
        state, rather than once per candidate.
        """
        return {}

    return {
        "plan": plan,
        "discover": discover,
        "dedupe": dedupe,
        "enrich_one": enrich_one,
        "sweep_gate": sweep_gate,
        "review": review,
        "finalize": finalize,
    }


# --- Routing ---------------------------------------------------------------


def route_after_dedupe(state: EcosystemState) -> list[Send] | str:
    """Fan out enrichment over fresh candidates, or move on if there are none."""
    fresh = state.get("fresh", [])
    if not fresh:
        return "sweep_gate"
    return [
        Send("enrich_one", EnrichOneState(candidate=candidate, run_id=state["run_id"]))
        for candidate in fresh
    ]


def route_after_enrich(state: EcosystemState) -> str:
    """Sweep again, or go to review.

    Another sweep is worth it only when the model said the scope is not
    exhausted, the sweep budget is unspent, and the last sweep actually found
    something new. Without that last condition a scope that keeps returning
    known outlets loops until the budget runs out.
    """
    if state.get("status") == RunStatus.ABORTED_BUDGET.value:
        return "review"
    if state.get("exhausted"):
        return "review"
    if state.get("sweeps", 0) >= state.get("max_sweeps", 2):
        return "review"
    if not state.get("fresh"):
        return "review"
    return "discover"
