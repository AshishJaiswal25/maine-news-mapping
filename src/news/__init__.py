"""The news pipeline: Media Cloud stories, article text, dedup, Claude geotags.

Separate from the outlet registry in ``src/agent`` and ``src/query``. The
registry records which outlets exist and what they claim to cover; this records
what was actually published in a recent window and which places it was about.
"""
