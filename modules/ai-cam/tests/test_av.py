"""Anti-virus scanning: the always-on EICAR check, and the optional ICAP scan
(infected / clean / fail-closed / fail-open) with the socket exchange stubbed."""
from __future__ import annotations

import pytest

from cam.services.document import av

CLEAN = b"a perfectly ordinary bank statement"
INFECTED_RESP = (b"ICAP/1.0 200 OK\r\nISTag: \"abc\"\r\n"
                 b"X-Infection-Found: Type=0; Resolution=2; Threat=Eicar-Test-Signature;\r\n"
                 b"Encapsulated: res-hdr=0, res-body=100\r\n\r\n")
CLEAN_RESP = b"ICAP/1.0 204 No Content\r\nISTag: \"abc\"\r\n\r\n"


@pytest.fixture()
def icap_on(monkeypatch):
    monkeypatch.setattr(av.settings, "av_icap_enabled", True)
    monkeypatch.setattr(av.settings, "av_icap_host", "icap.internal")
    monkeypatch.setattr(av.settings, "av_icap_port", 1344)
    monkeypatch.setattr(av.settings, "av_icap_service", "avscan")
    monkeypatch.setattr(av.settings, "av_fail_closed", True)


def test_eicar_always_quarantined_even_without_icap(monkeypatch):
    monkeypatch.setattr(av.settings, "av_icap_enabled", False)
    reason = av.scan(b"prefix " + av.EICAR_SIGNATURE, "invoice.txt")
    assert reason and "EICAR" in reason


def test_clean_file_passes_when_icap_disabled(monkeypatch):
    monkeypatch.setattr(av.settings, "av_icap_enabled", False)
    assert av.scan(CLEAN, "stmt.txt") is None


def test_icap_infected_quarantines(icap_on, monkeypatch):
    monkeypatch.setattr(av, "_icap_exchange", lambda *a, **k: INFECTED_RESP)
    reason = av.scan(CLEAN, "payload.pdf")
    assert reason and "malware detected by AV scan" in reason
    assert "Eicar-Test-Signature" in reason


def test_icap_clean_passes(icap_on, monkeypatch):
    monkeypatch.setattr(av, "_icap_exchange", lambda *a, **k: CLEAN_RESP)
    assert av.scan(CLEAN, "stmt.pdf") is None


def test_icap_unreachable_fail_closed(icap_on, monkeypatch):
    def boom(*a, **k):
        raise ConnectionRefusedError("icap down")

    monkeypatch.setattr(av, "_icap_exchange", boom)
    reason = av.scan(CLEAN, "stmt.pdf")
    assert reason and "fail-closed" in reason


def test_icap_unreachable_fail_open(icap_on, monkeypatch):
    monkeypatch.setattr(av.settings, "av_fail_closed", False)

    def boom(*a, **k):
        raise ConnectionRefusedError("icap down")

    monkeypatch.setattr(av, "_icap_exchange", boom)
    assert av.scan(CLEAN, "stmt.pdf") is None


def test_respmod_request_is_well_formed():
    req = av._build_respmod(b"hello", "x.pdf")
    assert req.startswith(b"RESPMOD icap://icap") or req.startswith(b"RESPMOD icap://")
    assert b"Allow: 204" in req
    assert b"Encapsulated: res-hdr=0" in req
    assert b"hello" in req  # body carried
