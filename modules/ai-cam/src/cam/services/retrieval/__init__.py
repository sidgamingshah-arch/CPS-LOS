"""retrieval service — an entity's published annual report, audited financials and
investor presentation, fetched from public sources only where automated access
is permitted, and handed to an analyst everywhere else.

Every request this package makes to anything outside the platform goes through
`fetcher.PoliteFetcher`. That is the spec's hard boundary (§5) made structural:
the fetcher only issues GET, never keeps or sends a cookie, never wears a
browser's User-Agent, and stops at the first login, human check, block or rate
limit without trying again. A static guard in tests/test_retrieval_fetcher.py
fails the build if any other module here builds an HTTP client of its own, so
the boundary holds for the whole package rather than for the callers that
remembered it.

Deliberately imports nothing. The modules here are built and loaded
independently; a package that imported them all would make the service's
smallest piece unloadable whenever its largest one was broken.
"""
