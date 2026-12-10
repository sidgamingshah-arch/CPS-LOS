"""The stored explanation of a published rating.

Model risk governance asks one question of an AI-assisted rating: can you show,
for this specific decision, what drove it? Every fact needed to answer that is
already in the database -- assessments, citations, decisions, derivations, engine
steps, findings -- but spread across fifteen tables and joined at read time. That
is not an audit trail, for two reasons.

IT MUST BE A SNAPSHOT, NOT A VIEW. If the explanation is assembled from live
tables whenever someone opens it, then a change to the assembling code changes
what an auditor sees for a rating published two years ago. The explanation is
therefore built once, at publish, and stored as one immutable document. Reading it
back is a single row fetch that touches no other table and runs no engine code.

IT MUST BE SELF-CONTAINED. Every verbatim quote, page anchor, source tier, weight
and operand is copied in. A reader must not need the ledger, the config file or
the codebase to follow the reasoning -- and must not be silently reading a
superseded row through a join.

The document is versioned (`DOCUMENT_VERSION`) so a later format change is
visible rather than ambiguous, and old documents are never rewritten.
"""
from .build import DOCUMENT_VERSION, build_explanation

__all__ = ["DOCUMENT_VERSION", "build_explanation"]
