"""Spend and abuse limits for the public ``/ask`` endpoint.

Every question costs real money, and a deployed URL can be called by anyone.
Two limits, both checked before a question is answered:

* **A daily spend cap** across all visitors, in USD, counted from the actual
  cost each answer recorded. Once reached, questions are refused until the
  next UTC day.
* **A per-visitor rate limit**, questions per rolling hour, keyed on the client
  address (the first ``X-Forwarded-For`` hop behind a proxy such as Render's).

State is in memory. A restart - including a free-tier host waking from sleep -
resets it, so the cap bounds spend per running instance rather than per
calendar day exactly. That is stated rather than hidden: it keeps the guard
dependency-free, and the per-request ceiling in ``UsageTracker`` still bounds
any single question.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from src.utils.config import settings

WINDOW_S = 3600.0


class AskRefusedError(Exception):
    """A question was refused before any spend. Carries a reader-facing reason."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class AskGuard:
    daily_budget_usd: float | None
    per_hour: int
    _day: str = ""
    _spent: float = 0.0
    _hits: dict[str, deque[float]] = field(default_factory=lambda: defaultdict(deque))
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @staticmethod
    def _today() -> str:
        return datetime.now(UTC).date().isoformat()

    def _roll_day(self) -> None:
        today = self._today()
        if today != self._day:
            self._day, self._spent = today, 0.0

    def check(self, client: str, now: float | None = None) -> None:
        """Raise ``AskRefusedError`` if this question must not be answered."""
        now = time.monotonic() if now is None else now
        with self._lock:
            self._roll_day()
            if self.daily_budget_usd is not None and self._spent >= self.daily_budget_usd:
                raise AskRefusedError(
                    429,
                    "The public demo has used today's question budget. "
                    "Please try again tomorrow, or explore the News map and Network tabs.",
                )
            hits = self._hits[client]
            while hits and now - hits[0] > WINDOW_S:
                hits.popleft()
            if self.per_hour and len(hits) >= self.per_hour:
                raise AskRefusedError(
                    429,
                    f"You've asked {self.per_hour} questions in the last hour. "
                    "Please wait a little before asking more.",
                )
            hits.append(now)

    def record(self, cost_usd: float) -> None:
        with self._lock:
            self._roll_day()
            self._spent += max(0.0, cost_usd)

    @property
    def spent_today(self) -> float:
        with self._lock:
            self._roll_day()
            return self._spent


def client_key(forwarded_for: str | None, peer: str | None) -> str:
    """The visitor's address: first forwarded hop if behind a proxy, else the peer."""
    if forwarded_for:
        return forwarded_for.split(",")[0].strip() or (peer or "unknown")
    return peer or "unknown"


guard = AskGuard(
    daily_budget_usd=settings.ask_daily_budget_usd,
    per_hour=settings.ask_rate_limit_per_hour,
)
