"""Deterministic connectors to external datasets.

Nothing in this package calls a language model. These are the sources that
replace model judgement with counting, which is the whole point of them: a
number we publish should be reproducible by anyone who re-runs the query.

Each connector is responsible for labelling its own rows with where they came
from, because the read side must never blur an external index with the outlet
registry a human reviewed.
"""

from src.sources import mediacloud

__all__ = ["mediacloud"]
