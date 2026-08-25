"""Public facade over the collection graph.

Callers (the CLI, the API, the MCP server) use ``EcosystemAgent`` and never
touch LangGraph directly, so the orchestration choice stays an implementation
detail. Three operations:

    discover()   run a sweep; stops at the review interrupt
    resume()     supply review decisions and finish the run
    status()     inspect a run without advancing it
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from src.agent.graph import build_graph
from src.agent.repository import JsonlRepository, Repository, StagedCandidate
from src.agent.schemas import DiscoveredOutlet, EnrichedOutlet, ReviewDecision
from src.agent.state import initial_state
from src.models.llm_client import UsageTracker
from src.utils.logger import get_logger

log = get_logger(__name__)


@dataclass
class RunOutcome:
    """Result of a graph invocation.

    ``awaiting_review`` is the normal, expected end state for a real run - the
    agent stages candidates and stops. It is not an error.
    """

    thread_id: str
    run_id: str | None
    status: str
    awaiting_review: bool
    discovered: list[DiscoveredOutlet] = field(default_factory=list)
    enriched: list[EnrichedOutlet] = field(default_factory=list)
    enrichment_failures: list[str] = field(default_factory=list)
    review_request: dict[str, Any] | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)
    search_notes: str = ""
    error: str | None = None

    @property
    def cost_usd(self) -> float:
        return float(self.usage.get("cost_usd", 0.0))

    def summary_line(self) -> str:
        parts = [
            f"status={self.status}",
            f"discovered={len(self.discovered)}",
            f"enriched={len(self.enriched)}",
        ]
        if self.enrichment_failures:
            parts.append(f"failed={len(self.enrichment_failures)}")
        parts.append(f"cost=${self.cost_usd:.4f}")
        return "  ".join(parts)


class EcosystemAgent:
    """Runs discovery and enrichment sweeps over Maine's information ecosystem."""

    def __init__(
        self,
        repository: Repository | None = None,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
        tracker: UsageTracker | None = None,
    ) -> None:
        self.repository = repository or JsonlRepository()
        self.tracker = tracker or UsageTracker()
        self.graph = build_graph(self.repository, checkpointer=checkpointer, tracker=self.tracker)

    async def discover(
        self,
        scope: str,
        *,
        target_count: int = 12,
        max_sweeps: int = 2,
        auto_approve: bool = False,
        thread_id: str | None = None,
    ) -> RunOutcome:
        """Run a discovery sweep over ``scope``.

        ``scope`` is free text: a county ("Washington County, Maine"), a theme
        ("tribal media across Maine"), or a town list. It goes into the prompt
        verbatim, so it can be as specific as the situation needs.

        Returns with ``awaiting_review=True`` unless ``auto_approve`` is set.
        """
        resolved_thread = thread_id or f"discover-{uuid.uuid4()}"
        config = {"configurable": {"thread_id": resolved_thread}}

        state = initial_state(
            scope=scope,
            target_count=target_count,
            max_sweeps=max_sweeps,
            auto_approve=auto_approve,
        )
        state["thread_id"] = resolved_thread

        log.info(
            "agent.discover",
            scope=scope,
            thread_id=resolved_thread,
            target_count=target_count,
            max_sweeps=max_sweeps,
        )
        result = await self.graph.ainvoke(state, config=config)
        return self._to_outcome(resolved_thread, result)

    async def resume(self, thread_id: str, decisions: Sequence[ReviewDecision]) -> RunOutcome:
        """Supply review decisions and let the run finish."""
        config = {"configurable": {"thread_id": thread_id}}
        payload = [decision.model_dump(mode="json") for decision in decisions]

        log.info("agent.resume", thread_id=thread_id, decisions=len(payload))
        result = await self.graph.ainvoke(Command(resume=payload), config=config)
        return self._to_outcome(thread_id, result)

    def pending(self, limit: int = 50) -> list[StagedCandidate]:
        """Candidates awaiting a human decision."""
        return self.repository.pending_candidates(limit)

    def status(self, thread_id: str) -> dict[str, Any]:
        """Current checkpointed state for a thread, without advancing it."""
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = self.graph.get_state(config)
        return {
            "thread_id": thread_id,
            "next": list(snapshot.next),
            "interrupts": [interrupt.value for interrupt in snapshot.interrupts],
            "status": snapshot.values.get("status"),
            "run_id": snapshot.values.get("run_id"),
            "discovered": len(snapshot.values.get("discovered", [])),
            "enriched": len(snapshot.values.get("enriched", [])),
            "usage": snapshot.values.get("usage", {}),
        }

    def _to_outcome(self, thread_id: str, result: dict[str, Any]) -> RunOutcome:
        """Normalize a graph result, whether it completed or hit the interrupt.

        LangGraph surfaces a pending interrupt under the ``__interrupt__`` key
        of the returned state rather than raising, so this is where a paused run
        is distinguished from a finished one.
        """
        interrupts = result.get("__interrupt__") or []
        review_request: dict[str, Any] | None = None
        if interrupts:
            value = interrupts[0].value
            review_request = value if isinstance(value, dict) else {"payload": value}

        return RunOutcome(
            thread_id=thread_id,
            run_id=result.get("run_id"),
            status="awaiting_review" if interrupts else result.get("status", "unknown"),
            awaiting_review=bool(interrupts),
            discovered=result.get("discovered", []),
            enriched=result.get("enriched", []),
            enrichment_failures=result.get("enrichment_failures", []),
            review_request=review_request,
            usage=result.get("usage") or self.tracker.summary(),
            unavailable=result.get("unavailable", []),
            search_notes=result.get("search_notes", ""),
            error=result.get("error"),
        )
