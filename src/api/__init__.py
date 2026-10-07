"""HTTP layer over the read-side query agent.

Exists because ``QueryAgent`` is a Python class and a browser cannot call one.
Nothing here holds domain logic: routes validate, delegate, and serialize. If a
rule about what an answer may claim ever appears in this package, it is in the
wrong place - that belongs in ``src/query``.
"""

from src.api.main import app, create_app

__all__ = ["app", "create_app"]
