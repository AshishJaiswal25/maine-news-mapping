"""Graph construction.

    START -> plan -> discover -> dedupe --(fan out)--> enrich_one --> sweep_gate
                        ^                                                 |
                        |------------- another sweep ---------------------|
                                                                          |
                                                       review -> finalize -> END

``dedupe`` fans out one enrichment branch per fresh candidate via ``Send``, so a
sweep of twelve outlets runs twelve concurrent enrichments rather than twelve
sequential ones. ``sweep_gate`` is the fan-in point where the sweep-again
decision is made once against merged state.

``review`` calls ``interrupt()``. With a checkpointer configured the process may
exit there and resume later with ``Command(resume=...)``, which is what makes
human review a durable step rather than a blocking prompt.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from src.agent.nodes import NodeContext, build_nodes, route_after_dedupe, route_after_enrich
from src.agent.repository import Repository
from src.agent.state import EcosystemState
from src.models.llm_client import UsageTracker
from src.utils.config import settings
from src.utils.logger import get_logger

log = get_logger(__name__)


def build_graph(
    repository: Repository,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    tracker: UsageTracker | None = None,
) -> Any:
    """Compile the collection graph.

    ``repository`` and ``tracker`` are injected rather than constructed here so
    tests can run the real graph against in-memory storage.
    """
    ctx = NodeContext(repository=repository, tracker=tracker or UsageTracker())
    nodes = build_nodes(ctx)

    builder: StateGraph = StateGraph(EcosystemState)

    for name, fn in nodes.items():
        builder.add_node(name, fn)

    builder.add_edge(START, "plan")
    builder.add_edge("plan", "discover")
    builder.add_edge("discover", "dedupe")

    # Fan out to one enrichment branch per fresh candidate, or skip straight to
    # the gate when the sweep found nothing new.
    builder.add_conditional_edges("dedupe", route_after_dedupe, ["enrich_one", "sweep_gate"])
    builder.add_edge("enrich_one", "sweep_gate")

    builder.add_conditional_edges(
        "sweep_gate", route_after_enrich, {"discover": "discover", "review": "review"}
    )
    builder.add_edge("review", "finalize")
    builder.add_edge("finalize", END)

    compiled = builder.compile(checkpointer=checkpointer or InMemorySaver())
    log.debug("graph.compiled", nodes=sorted(nodes))
    return compiled


@contextmanager
def postgres_checkpointer() -> Iterator[BaseCheckpointSaver]:
    """Durable checkpointer, so a run survives the review interrupt.

    ``from_conn_string`` is a context manager and takes a plain libpq URL, not
    SQLAlchemy's ``postgresql+psycopg://`` form - hence ``libpq_database_url``.

    ``setup()`` is idempotent and creates the checkpoint tables on first use.
    It writes to its own ``checkpoints*`` tables and does not touch the
    project's schema.
    """
    from langgraph.checkpoint.postgres import PostgresSaver

    with PostgresSaver.from_conn_string(settings.libpq_database_url) as checkpointer:
        checkpointer.setup()
        yield checkpointer
