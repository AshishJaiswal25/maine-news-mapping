"""Read-side conversational query layer.

Separate from ``src/agent/`` on purpose. The collection agent writes data, is
human-gated, costs real money per run, and works in batches. This layer reads
only, must answer in seconds, costs fractions of a cent, and can never write.
Those are opposite guarantees, so they get separate graphs and share only the
vocabularies and a storage protocol.

Design rules, all of them load-bearing:

1. **The model never writes a query.** It routes a question to one of a closed
   set of parameterized analytical tools. Text-to-SQL fails fluently and
   confidently; a fixed tool surface is auditable and far smaller to get wrong.

2. **Answers are grounded in returned rows only.** The extraction step sees the
   tool results and nothing else, and every answer records which tools ran with
   which parameters.

3. **"No coverage found" and "not surveyed yet" are never conflated.** Every
   answer carries a ``SurveyNote``. This is structural rather than a caveat the
   model is asked to remember, because in fluent prose that distinction is very
   easy to lose and the consequence is a funder misdirecting a grant.
"""

from src.query.agent import QueryAgent
from src.query.schemas import Answer, SurveyNote
from src.query.store import ArcGISQueryStore, JsonlQueryStore, QueryStore, build_query_store

__all__ = [
    "Answer",
    "ArcGISQueryStore",
    "JsonlQueryStore",
    "QueryAgent",
    "QueryStore",
    "SurveyNote",
    "build_query_store",
]
