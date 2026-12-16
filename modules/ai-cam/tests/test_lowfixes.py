"""Low-severity functional-review fixes that change behaviour: auditors can list
runs (read capability), and the export/import bundle round-trips settings."""
from __future__ import annotations

from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
import cam.services.orchestration.main as orch
from tests.conftest import make_user_headers


def test_auditor_and_analyst_can_list_runs():
    with TestClient(orch.app) as c:
        # previously required generate:run AND case:read, so auditors got 403
        assert c.get("/api/runs", headers=make_user_headers("auditor1", ["auditor"])).status_code == 200
        assert c.get("/api/runs", headers=make_user_headers("analyst1", ["analyst"])).status_code == 200


def test_bundle_settings_round_trip(admin_headers):
    with TestClient(mc.app) as c:
        original = c.get("/api/masters/settings", headers=admin_headers).json()
        prev = original.get("tagging_confidence_threshold", 0.55)
        try:
            bundle = c.get("/api/masters/export-bundle", headers=admin_headers).json()
            assert "settings" in bundle and "tagging_confidence_threshold" in bundle["settings"]
            bundle["settings"]["tagging_confidence_threshold"] = 0.8
            r = c.post("/api/masters/import-bundle",
                       json={"masters": [], "settings": bundle["settings"]}, headers=admin_headers)
            assert r.status_code == 200
            assert "tagging_confidence_threshold" in r.json()["settings_restored"]
            cur = c.get("/api/masters/settings", headers=admin_headers).json()
            assert cur["tagging_confidence_threshold"] == 0.8   # restored from the bundle
        finally:
            c.put("/api/masters/settings", json={"tagging_confidence_threshold": prev},
                  headers=admin_headers)  # leave the shared settings DB as we found it
