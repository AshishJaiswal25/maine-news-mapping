"""The collection agent.

Public entry point is ``EcosystemAgent`` in ``agent.py``. Everything else here
is internal structure:

    schemas.py      structured-output contracts (what the LLM must return)
    state.py        graph state channels
    repository.py   persistence boundary (protocol + in-memory / JSONL impls)
    memory.py       cross-sweep dedupe
    executor.py     tool loop and structured extraction
    nodes.py        node implementations
    graph.py        StateGraph wiring
"""

from src.agent.agent import EcosystemAgent, RunOutcome

__all__ = ["EcosystemAgent", "RunOutcome"]
