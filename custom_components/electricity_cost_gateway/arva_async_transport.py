"""Async HTTP acquisition using a caller-owned aiohttp-compatible session.

No session is created here. The caller must supply a dedicated, unauthenticated
session with TLS verification enabled and no private default headers/cookies.
For aiohttp, the caller must pass client_errors=(aiohttp.ClientError,).
"""
import asyncio
from collections.abc import Iterable
from datetime import datetime, timezone
from hashlib import sha256

from .arva_transport import MAX_BYTES, SOURCE, SourceDocument, TransportError


class AsyncArvaFetcher:
    """One in-flight retrieval per instance; cancellation releases the lock."""

    def __init__(self, session, *, deadline=30,
                 client_errors: Iterable[type[Exception]] = ()):
        if not 0 < deadline <= 60:
            raise ValueError("invalid deadline")
        errors = tuple(client_errors)
        if any(not isinstance(error, type) or not issubclass(error, Exception)
               or error is Exception for error in errors):
            raise ValueError("specific HTTP client exceptions required")
        self._errors = (TimeoutError, OSError, UnicodeError) + errors
        self._session = session
        self._deadline = deadline
        self._lock = asyncio.Lock()

    async def fetch(self):
        if self._lock.locked():
            raise TransportError("retrieval already in progress")
        async with self._lock:
            try:
                async with asyncio.timeout(self._deadline):
                    async with self._session.get(
                        SOURCE, allow_redirects=False, auto_decompress=False,
                        headers={"Accept": "text/html",
                                 "Accept-Encoding": "identity"},
                    ) as response:
                        if response.status != 200 or str(response.url) != SOURCE:
                            raise TransportError(
                                "unexpected source response",
                                category="http_response",
                                status_code=response.status)
                        if response.content_type != "text/html":
                            raise TransportError("unexpected content type")
                        if response.headers.get(
                            "Content-Encoding", "identity"
                        ).lower() != "identity":
                            raise TransportError("unsupported encoding")
                        length = response.content_length
                        if length is not None and not 0 < length <= MAX_BYTES:
                            raise TransportError("invalid content length")
                        payload = bytearray()
                        async for chunk in response.content.iter_chunked(65536):
                            if len(payload) + len(chunk) > MAX_BYTES:
                                raise TransportError("document too large")
                            payload.extend(chunk)
                        if not payload or (
                            length is not None and len(payload) != length
                        ):
                            raise TransportError("incomplete document")
                        if (response.charset or "utf-8").lower() not in (
                            "utf-8", "utf8"
                        ):
                            raise TransportError("unsupported charset")
                        html = payload.decode("utf-8-sig")
                        return SourceDocument(
                            html, datetime.now(timezone.utc),
                            sha256(payload).hexdigest(),
                        )
            except self._errors as exc:
                category = ("timeout" if isinstance(exc, TimeoutError)
                            else "connection")
                raise TransportError("source retrieval failed",
                                     category=category) from exc
