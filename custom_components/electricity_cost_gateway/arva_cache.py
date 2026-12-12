"""Versioned, atomic last-known-valid source cache.

Only store documents that pass the supplied semantic validator. A restored
document is always stale until refreshed; callers must not treat it as current.
The validator is responsible for source semantics and effective dates.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from .arva_parser import SOURCE
from .arva_transport import MAX_BYTES, SourceDocument

MAX_CACHE_BYTES = 6 * MAX_BYTES + 4096


class CacheError(ValueError):
    """Cache unavailable or invalid."""


def _validate(document, effective_from, validator, now):
    if document.source != SOURCE or type(effective_from) is not date:
        raise CacheError("invalid source or date")
    if document.retrieved_at.tzinfo is None or now.tzinfo is None:
        raise CacheError("timezone required")
    if document.retrieved_at > now:
        raise CacheError("future retrieval")
    if effective_from > now.astimezone(ZoneInfo("Europe/Oslo")).date():
        raise CacheError("future tariff")
    payload = document.html.encode("utf-8")
    # Transport hashes raw bytes; a UTF-8 BOM may have been removed.
    if not payload or len(payload) > MAX_BYTES:
        raise CacheError("invalid document size")
    if document.digest not in (
        sha256(payload).hexdigest(),
        sha256(b"\xef\xbb\xbf" + payload).hexdigest(),
    ):
        raise CacheError("document digest mismatch")
    return validator(document.html, effective_from)


def save_cache(path, document, effective_from, validator, *, now=None):
    """Validate before atomically replacing the previous cache.

    Caller serializes writes and rejects superseded snapshots.
    """
    now = now if now is not None else datetime.now(timezone.utc)
    snapshot = _validate(document, effective_from, validator, now)
    path = Path(path)
    record = {"version": 1, "source": document.source,
              "html": document.html, "digest": document.digest,
              "retrieved_at": document.retrieved_at.isoformat(),
              "effective_from": effective_from.isoformat()}
    encoded = json.dumps(record, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_CACHE_BYTES:
        raise CacheError("cache too large")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temporary = f.name
            f.write(encoded)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
    return snapshot


def load_cache(path, validator, *, now=None, max_age=timedelta(hours=48)):
    """Return validated snapshot, age status and retrieval timestamp."""
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        with Path(path).open("rb") as f:
            raw = f.read(MAX_CACHE_BYTES + 1)
        if len(raw) > MAX_CACHE_BYTES:
            raise CacheError("cache too large")
        record = json.loads(raw)
        if type(record["version"]) is not int or record["version"] != 1:
            raise CacheError("unsupported cache version")
        document = SourceDocument(
            record["html"], datetime.fromisoformat(record["retrieved_at"]),
            record["digest"], record["source"])
        effective_from = date.fromisoformat(record["effective_from"])
        snapshot = _validate(document, effective_from, validator, now)
        age = now - document.retrieved_at
        return snapshot, ("expired" if age > max_age else "stale"), document.retrieved_at
    except (OSError, ValueError, TypeError, KeyError, AttributeError,
            OverflowError) as exc:
        raise CacheError("cache unavailable or invalid") from exc
