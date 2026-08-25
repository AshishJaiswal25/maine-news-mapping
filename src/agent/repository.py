"""Persistence boundary for collection state.

The agent never talks to a database directly. It depends on the ``Repository``
protocol below, which covers exactly four things: what we have already seen
(for dedupe), run bookkeeping, staged candidates, and review decisions.

Two implementations ship here - an in-memory one for tests and a JSONL-backed
one for local runs. A ``PostgresRepository`` slots in later against the real
schema without touching the graph.

Note what is *not* here: no geography lookups and no spatial queries. Those go
through ArcGIS Enterprise's MCP catalog (``query_data``,
``find_address_candidates``), so this interface stays narrow.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from src.agent.schemas import DiscoveredOutlet, EnrichedOutlet, ReviewDecision
from src.utils.config import REPO_ROOT
from src.utils.logger import get_logger
from src.vocab import CandidateStatus, RunStatus, RunType

log = get_logger(__name__)

DEFAULT_STORE = REPO_ROOT / "data" / "collection_state.jsonl"


class StagedCandidate:
    """A candidate held for review, plus whatever enrichment has completed."""

    __slots__ = ("candidate", "enriched", "note", "reviewer", "run_id", "status")

    def __init__(
        self,
        candidate: DiscoveredOutlet,
        run_id: str,
        *,
        enriched: EnrichedOutlet | None = None,
        status: CandidateStatus = CandidateStatus.PENDING,
        reviewer: str | None = None,
        note: str | None = None,
    ) -> None:
        self.candidate = candidate
        self.run_id = run_id
        self.enriched = enriched
        self.status = status
        self.reviewer = reviewer
        self.note = note

    @property
    def dedupe_key(self) -> str:
        return self.candidate.dedupe_key

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": "candidate",
            "run_id": self.run_id,
            "dedupe_key": self.dedupe_key,
            "status": self.status.value,
            "reviewer": self.reviewer,
            "note": self.note,
            "candidate": self.candidate.model_dump(mode="json"),
            "enriched": self.enriched.model_dump(mode="json") if self.enriched else None,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> StagedCandidate:
        return cls(
            candidate=DiscoveredOutlet.model_validate(raw["candidate"]),
            run_id=raw["run_id"],
            enriched=(
                EnrichedOutlet.model_validate(raw["enriched"]) if raw.get("enriched") else None
            ),
            status=CandidateStatus(raw["status"]),
            reviewer=raw.get("reviewer"),
            note=raw.get("note"),
        )


class RunRecord:
    """Bookkeeping for one agent run, including what it cost."""

    __slots__ = (
        "candidates_found",
        "cost_usd",
        "error",
        "finished_at",
        "input_tokens",
        "model",
        "output_tokens",
        "parameters",
        "run_id",
        "run_type",
        "started_at",
        "status",
        "thread_id",
    )

    def __init__(
        self,
        run_id: str,
        run_type: RunType,
        model: str,
        parameters: dict[str, Any],
        thread_id: str | None = None,
    ) -> None:
        self.run_id = run_id
        self.run_type = run_type
        self.model = model
        self.parameters = parameters
        self.thread_id = thread_id
        self.status = RunStatus.RUNNING
        self.started_at = datetime.now(UTC)
        self.finished_at: datetime | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.candidates_found = 0
        self.error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": "run",
            "run_id": self.run_id,
            "run_type": self.run_type.value,
            "status": self.status.value,
            "model": self.model,
            "parameters": self.parameters,
            "thread_id": self.thread_id,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 4),
            "candidates_found": self.candidates_found,
            "error": self.error,
        }


@runtime_checkable
class Repository(Protocol):
    """What the agent needs from storage. Deliberately small."""

    def known_dedupe_keys(self) -> set[str]:
        """Identity keys already in the registry or already staged.

        Used to drop repeat discoveries before they cost an enrichment call.
        """
        ...

    def start_run(
        self,
        run_type: RunType,
        model: str,
        parameters: dict[str, Any],
        thread_id: str | None = None,
    ) -> str:
        """Open a run and return its id."""
        ...

    def finish_run(
        self,
        run_id: str,
        status: RunStatus,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        candidates_found: int = 0,
        error: str | None = None,
    ) -> None:
        """Close a run, recording its usage and outcome."""
        ...

    def stage_candidates(self, run_id: str, candidates: Sequence[DiscoveredOutlet]) -> int:
        """Stage new candidates for review. Returns how many were new."""
        ...

    def attach_enrichment(self, dedupe_key: str, enriched: EnrichedOutlet) -> None:
        """Attach an enrichment result to an already-staged candidate."""
        ...

    def record_review(self, decision: ReviewDecision) -> None:
        """Apply a human review verdict."""
        ...

    def pending_candidates(self, limit: int = 50) -> list[StagedCandidate]:
        """Candidates awaiting a human decision, oldest first."""
        ...

    def get_run(self, run_id: str) -> RunRecord | None:
        """Look up one run."""
        ...

    def recent_runs(self, limit: int = 20) -> list[RunRecord]:
        """Most recent runs, newest first."""
        ...


class InMemoryRepository:
    """Non-durable implementation. Used by tests and dry runs."""

    def __init__(self, seeded_keys: Iterable[str] = ()) -> None:
        self._runs: dict[str, RunRecord] = {}
        self._candidates: dict[str, StagedCandidate] = {}
        # Keys already in the production registry, which we must not re-stage.
        self._registry_keys: set[str] = set(seeded_keys)

    def known_dedupe_keys(self) -> set[str]:
        return self._registry_keys | set(self._candidates)

    def start_run(
        self,
        run_type: RunType,
        model: str,
        parameters: dict[str, Any],
        thread_id: str | None = None,
    ) -> str:
        run_id = str(uuid.uuid4())
        self._runs[run_id] = RunRecord(run_id, run_type, model, parameters, thread_id)
        log.info("run.started", run_id=run_id, run_type=run_type.value, model=model)
        return run_id

    def finish_run(
        self,
        run_id: str,
        status: RunStatus,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        candidates_found: int = 0,
        error: str | None = None,
    ) -> None:
        record = self._runs.get(run_id)
        if record is None:
            log.warning("run.finish_unknown", run_id=run_id)
            return
        record.status = status
        record.finished_at = datetime.now(UTC)
        record.input_tokens = input_tokens
        record.output_tokens = output_tokens
        record.cost_usd = cost_usd
        record.candidates_found = candidates_found
        record.error = error
        log.info(
            "run.finished",
            run_id=run_id,
            status=status.value,
            cost_usd=round(cost_usd, 4),
            candidates=candidates_found,
        )

    def stage_candidates(self, run_id: str, candidates: Sequence[DiscoveredOutlet]) -> int:
        added = 0
        for candidate in candidates:
            key = candidate.dedupe_key
            if key in self._candidates or key in self._registry_keys:
                continue
            self._candidates[key] = StagedCandidate(candidate, run_id)
            added += 1
        return added

    def attach_enrichment(self, dedupe_key: str, enriched: EnrichedOutlet) -> None:
        staged = self._candidates.get(dedupe_key)
        if staged is None:
            log.warning("enrichment.orphan", dedupe_key=dedupe_key)
            return
        staged.enriched = enriched

    def record_review(self, decision: ReviewDecision) -> None:
        staged = self._candidates.get(decision.dedupe_key)
        if staged is None:
            log.warning("review.unknown_candidate", dedupe_key=decision.dedupe_key)
            return
        staged.status = CandidateStatus.PROMOTED if decision.approved else CandidateStatus.REJECTED
        staged.reviewer = decision.reviewer
        staged.note = decision.note
        if decision.approved:
            # Promoted candidates join the registry, so later runs skip them.
            self._registry_keys.add(decision.dedupe_key)

    def pending_candidates(self, limit: int = 50) -> list[StagedCandidate]:
        pending = [
            staged
            for staged in self._candidates.values()
            if staged.status == CandidateStatus.PENDING
        ]
        return pending[:limit]

    def get_run(self, run_id: str) -> RunRecord | None:
        return self._runs.get(run_id)

    def recent_runs(self, limit: int = 20) -> list[RunRecord]:
        ordered = sorted(self._runs.values(), key=lambda r: r.started_at, reverse=True)
        return ordered[:limit]


class JsonlRepository(InMemoryRepository):
    """Append-only file-backed repository for local runs.

    Every mutation appends a record and the whole file is replayed on load, so
    state survives a process restart without requiring PostGIS. Append-only
    rather than rewrite-in-place because it doubles as an audit trail of what
    the agent proposed and what a human decided - useful while the real schema
    is still being settled.

    Not for concurrent writers; it takes no lock.
    """

    def __init__(self, path: Path | None = None) -> None:
        super().__init__()
        self.path = path or DEFAULT_STORE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._replay()

    def _replay(self) -> None:
        if not self.path.exists():
            return
        replayed = 0
        for line_number, line in enumerate(
            self.path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                # A truncated final line is expected after a hard kill; skip it
                # rather than refuse to start.
                log.warning("store.bad_line", path=str(self.path), line=line_number)
                continue
            if raw.get("kind") == "candidate":
                staged = StagedCandidate.from_json(raw)
                self._candidates[staged.dedupe_key] = staged
                if staged.status == CandidateStatus.PROMOTED:
                    self._registry_keys.add(staged.dedupe_key)
            elif raw.get("kind") == "run":
                record = RunRecord(
                    raw["run_id"],
                    RunType(raw["run_type"]),
                    raw["model"],
                    raw.get("parameters", {}),
                    raw.get("thread_id"),
                )
                record.status = RunStatus(raw["status"])
                record.started_at = datetime.fromisoformat(raw["started_at"])
                if raw.get("finished_at"):
                    record.finished_at = datetime.fromisoformat(raw["finished_at"])
                record.input_tokens = raw.get("input_tokens", 0)
                record.output_tokens = raw.get("output_tokens", 0)
                record.cost_usd = raw.get("cost_usd", 0.0)
                record.candidates_found = raw.get("candidates_found", 0)
                record.error = raw.get("error")
                self._runs[record.run_id] = record
            replayed += 1
        log.debug("store.replayed", path=str(self.path), records=replayed)

    def _append(self, payload: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")

    def start_run(
        self,
        run_type: RunType,
        model: str,
        parameters: dict[str, Any],
        thread_id: str | None = None,
    ) -> str:
        run_id = super().start_run(run_type, model, parameters, thread_id)
        self._append(self._runs[run_id].to_json())
        return run_id

    def finish_run(self, run_id: str, status: RunStatus, **kwargs: Any) -> None:
        super().finish_run(run_id, status, **kwargs)
        record = self._runs.get(run_id)
        if record is not None:
            self._append(record.to_json())

    def stage_candidates(self, run_id: str, candidates: Sequence[DiscoveredOutlet]) -> int:
        before = set(self._candidates)
        added = super().stage_candidates(run_id, candidates)
        for key in set(self._candidates) - before:
            self._append(self._candidates[key].to_json())
        return added

    def attach_enrichment(self, dedupe_key: str, enriched: EnrichedOutlet) -> None:
        super().attach_enrichment(dedupe_key, enriched)
        staged = self._candidates.get(dedupe_key)
        if staged is not None:
            self._append(staged.to_json())

    def record_review(self, decision: ReviewDecision) -> None:
        super().record_review(decision)
        staged = self._candidates.get(decision.dedupe_key)
        if staged is not None:
            self._append(staged.to_json())
