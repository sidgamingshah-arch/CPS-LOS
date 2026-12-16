"""The showcase seeder and the transaction it drives.

Nothing under tests/ referenced `seed_showcase` or `format_run`, which is why two
defects shipped unnoticed: the seeder reported success on a case with no CAM, and
`format_run` sent an upload field name the endpoint does not declare, so every
document attribution fell through to the classifier's guess.

These are unit tests over the scripts' own logic and their agreement with the API
they call — no running stack. The end-to-end behaviour is covered by running
`scripts/seed_showcase.py` against a live stack.
"""
from __future__ import annotations

import inspect
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import format_run
    import format_samples
    import seed_showcase
finally:
    sys.path.pop(0)


# ------------------------------------------------- agreement with the API
def test_uploads_use_the_field_name_the_endpoint_declares():
    """Found by reading the live showcase database: 13 of 15 documents carried an
    INFERRED party and 2 carried none. `format_run` sent `borrower_id` — the DB
    column's historical name — where `upload_document` declares `party_id`, so
    FastAPI dropped it silently and `vaf` fell back to a name match. An
    unattributed document is pooled into every party's block, which is the exact
    cross-contamination the per-entity design exists to prevent.
    """
    from cam.services.document.main import upload_document

    declared = set(inspect.signature(upload_document).parameters)
    assert "party_id" in declared and "borrower_id" not in declared

    source = (ROOT / "scripts" / "format_run.py").read_text()
    assert 'data["party_id"] = party_id' in source
    assert "borrower_id" not in source

    # the SPA already got this right; the two must not diverge again
    uploads = (ROOT / "frontend" / "src" / "api" / "uploads.ts").read_text()
    assert "party_id" in uploads


def test_a_consolidated_document_is_filed_against_the_transaction():
    """Attributing every document to the lead obligor STARVES the others: with all
    eleven filed against the parent, the subsidiary's per-entity blocks had no
    source at all and the trailer truthfully reported five sections with no facts.
    A consolidated or market document belongs to the transaction, which reaches
    every party; only an entity-specific one is filed against a party."""
    import format_samples as fs

    # the group's accounts, the group facility, the sector outlook: transaction
    for doctype in ("annual_report", "offer_letter", "marketing_reports",
                    "cad_report", "esg_report"):
        assert doctype not in fs.DOCUMENT_PARTY, doctype

    # a trade licence is issued to ONE legal entity, so there is one per obligor
    assert fs.DOCUMENT_PARTY["trade_license"] == "primary"
    per_entity = {(d[0], d[1]) for d in fs.PARTY_DOCUMENTS}
    assert ("trade_license", "subsidiary") in per_entity
    assert fs.SUBSIDIARY in fs.SUBSIDIARY_TRADE_LICENCE

    # ...and the uploader maps those names onto the case's real party ids
    source = (ROOT / "scripts" / "format_run.py").read_text()
    assert "def _party_ids(" in source
    assert "fs.DOCUMENT_PARTY.get(doctype" in source
    assert "fs.PARTY_DOCUMENTS" in source


def test_the_transaction_states_one_country_field():
    """`exposure_countries` is the only country field, so a showcase that also
    sent a primary was stating the same fact twice — and the comment claimed the
    two differed on this transaction, which they could not."""
    source = (ROOT / "scripts" / "format_run.py").read_text()
    body = source[source.index("def create_transaction"):source.index("def upload_and_tag")]
    assert '"exposure_countries": ["ae", "sa", "eg"]' in body
    assert '"booking_country"' not in body


def test_generation_failure_is_catchable():
    """`SystemExit` derives from BaseException, so raising it from a library called
    by two scripts walked straight through the caller's error handling and out of
    the process — which is how a failed showcase left a case behind with no
    message about it."""
    assert issubclass(format_run.GenerationFailed, Exception)
    assert not issubclass(format_run.GenerationFailed, SystemExit)
    source = (ROOT / "scripts" / "format_run.py").read_text()
    assert "raise SystemExit" not in source
    # ...and the seeder catches it
    seeder = (ROOT / "scripts" / "seed_showcase.py").read_text()
    assert "except (httpx.HTTPError, GenerationFailed)" in seeder


# ------------------------------------------------------------- convergence
class _FakeClient:
    """Enough of httpx.Client for find_existing: cases, then runs per case."""

    def __init__(self, cases, runs_by_case):
        self.cases, self.runs_by_case = cases, runs_by_case

    def get(self, url, headers=None, params=None):
        if url.endswith("/api/cases"):
            return _FakeResponse(self.cases)
        assert url.endswith("/api/runs"), url
        return _FakeResponse(self.runs_by_case.get(params["case_id"], []))


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


BORROWER = format_run.fs.BORROWER


def test_a_case_with_no_cam_does_not_count_as_already_seeded():
    """The defect: matching on the borrower name alone made every later run print
    "showcase transaction ready" and exit 0 after a generation had failed — the one
    moment the operator most needs to be told otherwise."""
    client = _FakeClient([{"id": "c1", "borrower_name": BORROWER}],
                         {"c1": [{"id": "r1", "cam_id": None}]})
    assert seed_showcase.find_existing(client, {}) is None


def test_the_drafted_case_is_found_past_a_broken_newer_one():
    """The list is newest-first, so a failed second attempt used to shadow the
    drafted one permanently."""
    client = _FakeClient(
        [{"id": "broken", "borrower_name": BORROWER},        # newest, no CAM
         {"id": "good", "borrower_name": BORROWER}],
        {"broken": [{"id": "r2", "cam_id": None}],
         "good": [{"id": "r1", "cam_id": "cam-1"}]})
    found = seed_showcase.find_existing(client, {})
    assert found is not None
    case, cam_id = found
    assert case["id"] == "good" and cam_id == "cam-1"


def test_another_borrower_is_never_adopted():
    client = _FakeClient([{"id": "x", "borrower_name": "Someone Else Ltd"}],
                         {"x": [{"id": "r", "cam_id": "cam-x"}]})
    assert seed_showcase.find_existing(client, {}) is None


def test_the_ready_banner_requires_a_cam(capsys):
    """`links()` printed "showcase transaction ready" unconditionally and merely
    omitted a line when there was no CAM."""
    seed_showcase.links({"id": "c1"}, "cam-1")
    out = capsys.readouterr().out
    assert "showcase transaction ready" in out and "cam-1" in out
    # the no-CAM path is a failure and never reaches this function
    with pytest.raises(TypeError):
        seed_showcase.links({"id": "c1"})       # type: ignore[call-arg]


def test_the_launcher_does_not_record_a_failed_showcase_as_done():
    """`.seeded` was written whatever happened, so a half-seeded showcase was never
    retried and every later start skipped past it."""
    source = (ROOT / "scripts" / "launch.py").read_text()
    step = source[source.index("def seed_first_run"):source.index("def main()")]
    failure = step.index("showcase did not complete")
    marker = step.index('marker.write_text("ok')
    assert failure < marker, "the failure path must return before the marker is written"
    assert "return" in step[failure:marker]
