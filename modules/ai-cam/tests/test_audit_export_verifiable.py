"""The CSV export's `hash` column must be recomputable by whoever receives it.

The preimage is `prev_hash + canonical(core_fields)`, and `core_fields` includes
`id`, `actor_roles` and `prev_hash` — none of which were in the file. So the
format named first in the UI, the one ADR-0029 redesigned for the external
examiner, carried a hash column its recipient could not verify a single row of.
`detail` was also written with `json.dumps` defaults rather than canonical form,
which changes the bytes and therefore the digest.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json

from fastapi.testclient import TestClient

import cam.services.audit.main as audit
from cam.services.audit.main import _canonical
from tests.conftest import make_service_headers, make_user_headers

AUDITOR = make_user_headers("auditor1", ["auditor"])


def _seed(client) -> None:
    client.post("/api/audit/events", headers=make_service_headers("orchestration"), json={
        "action": "cam.finalised", "entity_type": "cam", "entity_id": "cam-csv",
        "case_id": "case-csv", "run_id": "run-csv", "cam_id": "cam-csv",
        "actor": "reviewer1", "actor_roles": ["reviewer", "analyst"],
        "detail": {"entity_label": "CAM — Acme Steel", "zulu": 1, "alpha": "x",
                   "nested": {"b": 2, "a": 1}}})


def test_a_recipient_of_the_csv_can_recompute_every_hash_in_it():
    with TestClient(audit.app) as c:
        _seed(c)
        body = c.get("/api/audit/export?format=csv", headers=AUDITOR).text
    rows = list(csv.DictReader(io.StringIO(body)))
    assert rows, "the export is empty"

    for row in rows:
        core = {
            "id": row["id"],
            "ts": row["ts"],
            "actor": row["actor"],
            "actor_roles": [r for r in row["actor_roles"].split("|") if r],
            "action": row["action"],
            "entity_type": row["entity_type"],
            "entity_id": row["entity_id"] or None,
            "case_id": row["case_id"] or None,
            "run_id": row["run_id"] or None,
            "cam_id": row["cam_id"] or None,
            "correlation_id": row["correlation_id"],
            "detail": json.loads(row["detail"]),
        }
        expected = hashlib.sha256(
            (row["prev_hash"] + _canonical(core)).encode()).hexdigest()
        assert expected == row["hash"], row["seq"]


def test_the_detail_column_is_written_canonically():
    """Not `json.dumps` defaults: the hash is computed over this exact byte
    sequence, so a recipient re-serialising a pretty-printed detail gets a
    different digest and concludes the trail is broken."""
    with TestClient(audit.app) as c:
        _seed(c)
        body = c.get("/api/audit/export?format=csv&cam_id=cam-csv",
                     headers=AUDITOR).text
    row = next(r for r in csv.DictReader(io.StringIO(body)))
    detail = row["detail"]
    assert ", " not in detail and '": ' not in detail      # no default separators
    assert detail == _canonical(json.loads(detail))         # keys sorted, compact
    # and the label is still in its own column, for a reader rather than a hash
    assert row["subject"] == "CAM — Acme Steel"


def test_the_json_export_still_verifies_and_carries_the_same_fields():
    with TestClient(audit.app) as c:
        _seed(c)
        rows = json.loads(c.get("/api/audit/export?format=json",
                                headers=AUDITOR).text)
    for row in rows:
        core = {k: row[k] for k in ("id", "ts", "actor", "actor_roles", "action",
                                    "entity_type", "entity_id", "case_id", "run_id",
                                    "cam_id", "correlation_id", "detail")}
        expected = hashlib.sha256(
            (row["prev_hash"] + _canonical(core)).encode()).hexdigest()
        assert expected == row["hash"], row["seq"]
