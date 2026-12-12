"""Dedicated HTTP session lifecycle for the Arva provider.

The Home Assistant runtime supplies aiohttp. Import it only when opening the
session so the standalone parser and offline tests remain dependency-free.
"""
from contextlib import asynccontextmanager

from .arva_async_transport import AsyncArvaFetcher


@asynccontextmanager
async def open_arva_fetcher(*, deadline=30):
    """Yield an isolated fetcher and close its session on exit.

    No request is sent until the caller invokes fetch(). Default connector TLS
    verification remains enabled. No environment proxies, cookies or auth.
    """
    import aiohttp

    # Force-close prevents aiohttp's persistent-connection retry path from
    # replaying an idempotent GET after a response-side disconnect.
    connector = aiohttp.TCPConnector(force_close=True)
    session_context = aiohttp.ClientSession(
        connector=connector,
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
        auto_decompress=False,
        headers={"User-Agent": "ElectricityCostGateway/0.1"},
    )
    async with session_context as session:
        # aiohttp 3.14.x retries idempotent requests after some persistent
        # connection failures. Disable its private retry switch explicitly;
        # fail closed if the pinned client's control is absent.
        if not hasattr(session, "_retry_connection"):
            raise RuntimeError("unsupported aiohttp retry control")
        session._retry_connection = False
        yield AsyncArvaFetcher(session, deadline=deadline,
                               client_errors=(aiohttp.ClientError,))
