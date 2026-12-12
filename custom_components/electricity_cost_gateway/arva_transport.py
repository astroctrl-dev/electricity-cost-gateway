"""Bounded, unauthenticated Arva HTTPS retrieval.

Offline candidate. Do not schedule retrieval until source terms are checked.
The timeout is a socket inactivity limit, not a hard end-to-end deadline.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .arva_parser import SOURCE

MAX_BYTES = 2_000_000
SOCKET_TIMEOUT = 15


class TransportError(RuntimeError):
    """Source retrieval failed."""

    def __init__(self, message, *, category="connection", status_code=None):
        super().__init__(message)
        self.category = category
        self.status_code = status_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class SourceDocument:
    html: str
    retrieved_at: datetime
    digest: str
    source: str = SOURCE


def fetch_document(*, opener=None):
    """Fetch only the fixed public source; reject redirects and bad responses."""
    opener = opener if opener is not None else build_opener(_NoRedirect())
    request = Request(SOURCE, headers={
        "Accept": "text/html", "Accept-Encoding": "identity",
        "User-Agent": "ElectricityCostGateway/0.1",
    })
    try:
        with opener.open(request, timeout=SOCKET_TIMEOUT) as response:
            if response.status != 200 or response.geturl() != SOURCE:
                raise TransportError("unexpected source response")
            headers = response.headers
            if headers.get_content_type() != "text/html":
                raise TransportError("unexpected content type")
            if headers.get("Content-Encoding", "identity").lower() != "identity":
                raise TransportError("unsupported content encoding")
            length = headers.get("Content-Length")
            if length is not None:
                if not length.isascii() or not length.isdecimal():
                    raise TransportError("invalid content length")
                if int(length) > MAX_BYTES:
                    raise TransportError("document too large")
            payload = response.read(MAX_BYTES + 1)
            if not payload or len(payload) > MAX_BYTES:
                raise TransportError("invalid document size")
            if length is not None and len(payload) != int(length):
                raise TransportError("incomplete document")
            charset = headers.get_content_charset() or "utf-8"
            if charset.lower() not in ("utf-8", "utf8"):
                raise TransportError("unsupported charset")
            html = payload.decode("utf-8-sig", errors="strict")
    except (HTTPError, URLError, OSError, UnicodeError) as exc:
        raise TransportError("source retrieval failed") from exc
    return SourceDocument(html, datetime.now(timezone.utc),
                          sha256(payload).hexdigest())
