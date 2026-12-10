"""Application-layer encryption at rest (NFR-08).

Optional defence in depth beneath the deployment's volume/disk encryption: the
document service encrypts binaries and text extracts through here before they
reach the blob store, so plaintext never lands on disk or in the blob account.

Backward-compatible by design: ciphertext carries a short header, so enabling
encryption leaves already-stored plaintext readable, and reads transparently
decrypt only what was actually encrypted. When the feature is off, `encrypt`
returns its input unchanged and nothing on disk changes.

Fernet (AES-128-CBC + HMAC-SHA256, from `cryptography`). Key material comes
from the env var NAMED by ``settings.encryption_key_env`` — never stored on
Settings or logged (NFR-06). Set multiple comma-separated keys to rotate: the
first encrypts, and any of them can decrypt (MultiFernet), so you roll a new
key in front and retire the old one once data has been re-written.
"""
from __future__ import annotations

import os

_HEADER = b"CAMenc1:"  # marks an app-encrypted payload (vs legacy plaintext)


class EncryptionError(RuntimeError):
    """Encryption/decryption was required but the key material is unusable
    (missing when enabled, malformed, or wrong for existing ciphertext)."""


def _keys(settings) -> list[str]:
    """Configured Fernet keys, in priority order (first = primary/encrypting)."""
    raw = os.environ.get(settings.encryption_key_env, "")
    return [k.strip() for k in raw.split(",") if k.strip()]


def _multifernet(settings):
    keys = _keys(settings)
    if not keys:
        return None
    from cryptography.fernet import Fernet, MultiFernet
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except Exception as exc:  # malformed key(s)
        raise EncryptionError(
            f"the key(s) in ${settings.encryption_key_env} are not valid Fernet "
            "keys (generate one with Fernet.generate_key())") from exc


def enabled(settings) -> bool:
    """True when encryption is switched on AND at least one key is configured."""
    return bool(settings.encryption_at_rest_enabled) and bool(_keys(settings))


def encrypt(settings, data: bytes) -> bytes:
    """Return `data` encrypted (header + Fernet token) when enabled, else `data`
    unchanged. Fail-closed: if the feature is enabled but no key is configured we
    raise rather than silently persist plaintext."""
    if not settings.encryption_at_rest_enabled:
        return data
    mf = _multifernet(settings)
    if mf is None:
        raise EncryptionError(
            f"encryption_at_rest is enabled but no key is set in "
            f"${settings.encryption_key_env}")
    return _HEADER + mf.encrypt(data)


def decrypt(settings, data: bytes) -> bytes:
    """Inverse of `encrypt`. Data without the header is returned unchanged
    (legacy plaintext, or written while encryption was off). Header'd data is
    decrypted; a missing/wrong key raises EncryptionError rather than returning
    corrupt bytes."""
    if not data.startswith(_HEADER):
        return data
    mf = _multifernet(settings)
    if mf is None:
        raise EncryptionError(
            f"found encrypted data but no key is set in ${settings.encryption_key_env}")
    from cryptography.fernet import InvalidToken
    try:
        return mf.decrypt(data[len(_HEADER):])
    except InvalidToken as exc:
        raise EncryptionError(
            "could not decrypt data at rest — wrong or rotated-out key") from exc
