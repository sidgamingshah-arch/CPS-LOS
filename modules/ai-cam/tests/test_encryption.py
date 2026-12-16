"""Application-layer encryption at rest (NFR-08).

Two layers: the `crypto` primitive (header framing, round-trip, backward
compatibility, rotation, fail-closed key handling) and its transparent wiring
into the document storage layer (on-disk/blob bytes are ciphertext, reads
round-trip, and pre-existing plaintext stays readable when the feature is
switched on). All keys are throwaway Fernet keys minted per-test.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from cam.common import crypto
from cam.services.document import storage

_ENV = "CAM_ENCRYPTION_KEY_TEST"


def _settings(monkeypatch, *, enabled, keys):
    """A minimal settings stand-in + the env var the keys live in."""
    if keys is None:
        monkeypatch.delenv(_ENV, raising=False)
    else:
        monkeypatch.setenv(_ENV, keys if isinstance(keys, str) else ",".join(keys))
    return SimpleNamespace(encryption_at_rest_enabled=enabled, encryption_key_env=_ENV)


# ---- crypto primitive -----------------------------------------------------

def test_disabled_is_passthrough(monkeypatch):
    s = _settings(monkeypatch, enabled=False, keys=None)
    assert crypto.encrypt(s, b"hello") == b"hello"
    assert crypto.decrypt(s, b"hello") == b"hello"
    assert crypto.enabled(s) is False


def test_enabled_round_trip_hides_plaintext(monkeypatch):
    s = _settings(monkeypatch, enabled=True, keys=Fernet.generate_key().decode())
    ct = crypto.encrypt(s, b"borrower PAN ABCDE1234F")
    assert ct.startswith(b"CAMenc1:")
    assert b"borrower PAN" not in ct
    assert crypto.decrypt(s, ct) == b"borrower PAN ABCDE1234F"
    assert crypto.enabled(s) is True


def test_legacy_plaintext_still_readable_when_enabled(monkeypatch):
    # data written before encryption was turned on has no header -> passthrough
    s = _settings(monkeypatch, enabled=True, keys=Fernet.generate_key().decode())
    assert crypto.decrypt(s, b"pre-existing plaintext extract") == b"pre-existing plaintext extract"


def test_enabled_without_key_fails_closed(monkeypatch):
    s = _settings(monkeypatch, enabled=True, keys=None)
    with pytest.raises(crypto.EncryptionError):
        crypto.encrypt(s, b"never store this as plaintext")
    assert crypto.enabled(s) is False  # no key -> not actually enabled


def test_malformed_key_raises(monkeypatch):
    s = _settings(monkeypatch, enabled=True, keys="not-a-valid-fernet-key")
    with pytest.raises(crypto.EncryptionError):
        crypto.encrypt(s, b"x")


def test_key_rotation_multifernet(monkeypatch):
    old = Fernet.generate_key().decode()
    new = Fernet.generate_key().decode()
    s_old = _settings(monkeypatch, enabled=True, keys=old)
    token = crypto.encrypt(s_old, b"rotate me")
    # roll the new key in front: primary encrypts, either decrypts
    s_rot = _settings(monkeypatch, enabled=True, keys=[new, old])
    assert crypto.decrypt(s_rot, token) == b"rotate me"
    fresh = crypto.encrypt(s_rot, b"written after rotation")
    # once the old key is retired it can no longer read data written with the new one
    s_new_only = _settings(monkeypatch, enabled=True, keys=old)
    with pytest.raises(crypto.EncryptionError):
        crypto.decrypt(s_new_only, fresh)


def test_decrypt_ciphertext_without_key_raises(monkeypatch):
    s = _settings(monkeypatch, enabled=True, keys=Fernet.generate_key().decode())
    ct = crypto.encrypt(s, b"payload")
    s_nokey = _settings(monkeypatch, enabled=True, keys=None)
    with pytest.raises(crypto.EncryptionError):
        crypto.decrypt(s_nokey, ct)


# ---- storage integration --------------------------------------------------

def _enable_on_storage(monkeypatch):
    monkeypatch.setattr(storage.settings, "encryption_at_rest_enabled", True)
    monkeypatch.setattr(storage.settings, "encryption_key_env", _ENV)
    monkeypatch.setenv(_ENV, Fernet.generate_key().decode())


def test_local_extract_encrypted_on_disk_and_round_trips(monkeypatch):
    monkeypatch.setattr(storage.settings, "blob_backend", "local")
    _enable_on_storage(monkeypatch)

    storage.write_extract("enc-doc-1", "confidential extracted text")
    on_disk = (storage.settings.extract_dir / "enc-doc-1.txt").read_bytes()
    assert on_disk.startswith(b"CAMenc1:")
    assert b"confidential extracted text" not in on_disk       # not plaintext at rest
    assert storage.read_extract("enc-doc-1") == "confidential extracted text"


def test_local_blob_encrypted_on_disk(monkeypatch):
    monkeypatch.setattr(storage.settings, "blob_backend", "local")
    _enable_on_storage(monkeypatch)

    storage.write_blob("enc-doc-2", ".pdf", b"%PDF-1.7 borrower financials")
    on_disk = (storage.settings.blob_dir / "enc-doc-2.pdf").read_bytes()
    assert on_disk.startswith(b"CAMenc1:")
    assert b"borrower financials" not in on_disk


def test_local_plaintext_written_before_enabling_still_reads(monkeypatch):
    monkeypatch.setattr(storage.settings, "blob_backend", "local")
    # write with encryption OFF (default) ...
    monkeypatch.setattr(storage.settings, "encryption_at_rest_enabled", False)
    storage.write_extract("legacy-doc", "written as plaintext")
    assert (storage.settings.extract_dir / "legacy-doc.txt").read_bytes() == b"written as plaintext"
    # ... then turn encryption ON and confirm the old file is still readable
    _enable_on_storage(monkeypatch)
    assert storage.read_extract("legacy-doc") == "written as plaintext"


def test_azure_path_uploads_ciphertext(monkeypatch):
    from tests.test_azure_blob import FakeContainer
    monkeypatch.setattr(storage.settings, "blob_backend", "azure")
    _enable_on_storage(monkeypatch)
    stores = {storage.settings.azure_blob_container_blobs: {},
              storage.settings.azure_blob_container_extracts: {}}
    monkeypatch.setattr(storage, "_container", lambda name: FakeContainer(stores[name]))

    storage.write_extract("az-doc", "azure secret text")
    stored = stores[storage.settings.azure_blob_container_extracts]["az-doc.txt"]
    assert stored.startswith(b"CAMenc1:")
    assert b"azure secret text" not in stored
    assert storage.read_extract("az-doc") == "azure secret text"
