"""Cross-service reads the output service makes, isolated behind small functions
so tests can monkeypatch them. Every call goes through the gateway (NFR-04) with
a service token.

This one does not fail open. Everywhere else an unreachable service degrades the
output; here the cost of guessing is destroying a signed memo the bank was
required to keep, so the caller treats an exception as "do not delete".
"""
from __future__ import annotations

from urllib.parse import quote

from cam.common.config import get_settings
from cam.common.http import gateway_client, gateway_headers, raise_for_error

settings = get_settings("output")


def fetch_legal_holds() -> dict:
    """The document service's legal-hold list: `{case_ids, holds}`.

    The hold is a property of the TRANSACTION, so it lives on the Case and is
    read from there — one place a hold lives, rather than a flag on every
    service's rows that a failed fan-out could leave half-set.
    """
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get("/api/cases/holds", headers=gateway_headers(settings))
        raise_for_error(resp, "legal holds")
        return resp.json()


def fetch_case(case_id: str) -> dict:
    """The transaction a signed memo is about, with its parties: who each
    Financial Analysis block is about, and which industry each is in, for the
    portfolio peers (ADR-0050). Raises when the document service cannot say."""
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get(f"/api/cases/{quote(case_id, safe='')}",
                          headers=gateway_headers(settings))
        raise_for_error(resp, "case lookup")
        return resp.json()


def fetch_industry(industry_code: str) -> dict:
    """The published industry master for a code (its sector among it), or `{}`
    when none is published. Raises when master-config cannot say."""
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get(f"/api/masters/resolve/kpi-set/{quote(industry_code, safe='')}",
                          headers=gateway_headers(settings))
        raise_for_error(resp, "industry lookup")
        return (resp.json() or {}).get("industry") or {}


def fetch_section_periods(run_id: str, section_code: str) -> dict[str, list[str]]:
    """The periods of the facts extracted for each block of a run's section,
    keyed by the block's party (`cam.common.peers.party_key`; `""` for a section
    drafted as one block): where a signed memo's year-end is read when its text
    does not say it (ADR-0050). `{}` when the run has no such section; raises when
    orchestration cannot say, so the memo is read again later."""
    from cam.common import peers as peer_rules
    if not run_id:
        return {}
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get(f"/api/runs/{quote(run_id, safe='')}/sections/"
                          f"{quote(section_code, safe='')}/evidence",
                          headers=gateway_headers(settings))
        if resp.status_code == 404:
            return {}
        raise_for_error(resp, "section evidence")
        out: dict[str, list[str]] = {}
        for block in (resp.json() or {}).get("blocks") or []:
            key = peer_rules.party_key(block.get("subject_name") or "")
            out.setdefault(key, []).extend(
                str(f.get("period") or "") for f in block.get("facts") or []
                if isinstance(f, dict) and f.get("period"))
        return out
