"""Serialized orchestration for Arva source retrieval and validated storage.

The effective date resolver must independently validate the source metadata.
This module does not schedule requests or provide Home Assistant entities.
"""
import asyncio
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .arva_metadata import resolve_effective_date
from .arva_cache import CacheError, load_cache, save_cache
from .arva_parser import TariffError, parse_tariff
from .arva_transport import TransportError


@dataclass(frozen=True)
class ProviderState:
    snapshot: dict | None
    status: str
    last_success: datetime | None = None
    error: str | None = None


class ArvaProvider:
    def __init__(self, fetcher, cache_path, resolve_date=resolve_effective_date, *,
                 clock=lambda: datetime.now(timezone.utc),
                 budget_window=lambda: timedelta(hours=24)):
        self._fetcher = fetcher
        self._path = Path(cache_path)
        self._attempt_path = self._path.with_name(self._path.name + ".attempt")
        self._attempt_lock_path = self._attempt_path.with_name(
            self._attempt_path.name + ".lock")
        self._resolve_date = resolve_date
        self._clock = clock
        self._budget_window = budget_window
        self._lock = asyncio.Lock()
        self._state = ProviderState(None, "unavailable")
        self._last_attempt = "none"
        self._reservation_at = None
        self._request_dispatched = False
        self._failure_category = None
        self._http_status = None

    @property
    def state(self):
        state = self._state
        if state.snapshot is None or state.last_success is None:
            return state
        now = self._clock()
        local_date = now.astimezone(ZoneInfo("Europe/Oslo")).date()
        active_start = date(local_date.year, 1, 1)
        verified_date = state.last_success.astimezone(
            ZoneInfo("Europe/Oslo")).date()
        fresh = (
            state.status == "fresh"
            and state.snapshot["effective_from"].year == local_date.year
            and state.snapshot["effective_from"] <= local_date
            and verified_date >= active_start
            and timedelta(0) <= now - state.last_success <= timedelta(days=7)
        )
        status = "fresh" if fresh else "stale"
        if state.status != status:
            return ProviderState(state.snapshot, status, state.last_success,
                                 state.error)
        return state

    def _validate(self, html, effective_from):
        if self._resolve_date_for(html, effective_from) != effective_from:
            raise TariffError("source effective date mismatch")
        return parse_tariff(html, effective_from)

    def _resolve_date_for(self, html, as_of):
        """Resolve against Oslo's date while preserving injected one-arg resolvers."""
        if self._resolve_date is resolve_effective_date:
            if isinstance(as_of, datetime):
                as_of = as_of.astimezone(ZoneInfo("Europe/Oslo")).date()
            return self._resolve_date(html, as_of)
        return self._resolve_date(html)

    async def restore(self):
        async with self._lock:
            try:
                with self._attempt_path.open("r", encoding="utf-8") as handle:
                    attempt_record = json.load(handle)
                    self._reservation_at = datetime.fromisoformat(
                        attempt_record["reserved_at"])
                    self._last_attempt = attempt_record.get("request_state", "reserved")
                    self._request_dispatched = self._last_attempt == "dispatched"
                    self._failure_category = attempt_record.get("failure_category")
                    self._http_status = attempt_record.get("http_status")
            except (FileNotFoundError, OSError, ValueError, KeyError, TypeError):
                self._reservation_at = None
            # Do not let an older disk record replace a successful refresh.
            if self._state.last_success is not None:
                return self.state
            try:
                snapshot, status, retrieved_at = await asyncio.to_thread(
                    load_cache, self._path, self._validate, now=self._clock())
                self._state = ProviderState(snapshot, status, retrieved_at)
            except CacheError:
                self._state = ProviderState(None, "unavailable",
                                            error="cache unavailable")
            return self.state

    async def refresh(self):
        if self._lock.locked():
            raise TransportError("provider operation already in progress")
        async with self._lock:
            try:
                reserved = await asyncio.to_thread(self._reserve_attempt)
                if not reserved:
                    self._last_attempt = "suppressed"
                    self._request_dispatched = False
                    return self._budget_limited_state()
                self._last_attempt = "attempted"
                self._request_dispatched = True
                await asyncio.to_thread(self._persist_attempt_metadata)
                try:
                    document = await self._fetcher.fetch()
                except TransportError as exc:
                    self._failure_category = exc.category
                    self._http_status = exc.status_code
                    await asyncio.to_thread(self._persist_attempt_metadata)
                    raise
                try:
                    effective = self._resolve_date_for(
                        document.html,
                        self._clock().astimezone(ZoneInfo("Europe/Oslo")).date())
                except TariffError as exc:
                    exc.category = "metadata_effective_date"
                    raise
                current = self._state.snapshot
                if current and effective < current["effective_from"]:
                    error = TariffError("superseded tariff")
                    error.category = "freshness_rejection"
                    raise error
                if (self._state.last_success is not None and
                        document.retrieved_at < self._state.last_success):
                    error = TariffError("superseded retrieval")
                    error.category = "freshness_rejection"
                    raise error
                # Shield storage from cancellation; do not release the lock
                # while the atomic write is still running.
                write = asyncio.create_task(asyncio.to_thread(
                    save_cache, self._path, document, effective,
                    self._validate, now=self._clock()))
                cancelled = False
                # Wait on a completion signal that never carries the write error.
                completed = asyncio.Event()
                write.add_done_callback(lambda _: completed.set())
                try:
                    while not write.done():
                        try:
                            await completed.wait()
                        except asyncio.CancelledError:
                            cancelled = True
                    snapshot = write.result()
                    self._state = ProviderState(snapshot, "fresh",
                                                document.retrieved_at)
                    self._failure_category = None
                    self._http_status = None
                finally:
                    if cancelled:
                        if write.done() and not write.cancelled():
                            # Retrieve any exception even when cancellation wins.
                            failure = write.exception()
                            if failure is not None:
                                old = self.state
                                self._state = ProviderState(
                                    old.snapshot,
                                    "expired" if old.status == "expired" else
                                    "stale" if old.snapshot is not None else
                                    "unavailable",
                                    old.last_success, type(failure).__name__)
                        raise asyncio.CancelledError
            except (TransportError, TariffError, CacheError, OSError) as exc:
                if isinstance(exc, TariffError):
                    self._failure_category = getattr(
                        exc, "category", "tariff_table_footnote")
                elif isinstance(exc, (CacheError, OSError)):
                    self._failure_category = "cache_failure"
                await asyncio.to_thread(self._persist_attempt_metadata)
                old = self._state
                self._state = ProviderState(
                    old.snapshot,
                    old.status if old.snapshot is not None else "unavailable",
                    old.last_success, type(exc).__name__)
            except asyncio.CancelledError:
                self._failure_category = "cancelled"
                await asyncio.to_thread(self._persist_attempt_metadata)
                raise
            return self.state

    def _reserve_attempt(self):
        """Lock shared budget and persist its reservation before GET."""
        self._attempt_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._attempt_path.with_name(self._attempt_path.name + ".lock")
        lock = lock_path.open("a+")
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            try:
                with self._attempt_path.open("r", encoding="utf-8") as handle:
                    previous = datetime.fromisoformat(json.load(handle)["reserved_at"])
            except FileNotFoundError:
                previous = None
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                self._unlock_attempt(lock)
                return None
            now = self._clock()
            if previous is not None and now - previous < self._budget_window():
                self._unlock_attempt(lock)
                return None
            temporary = self._attempt_path.with_name(self._attempt_path.name + ".tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump({"reserved_at": now.isoformat(),
                           "request_state": "reserved",
                           "failure_category": None, "http_status": None}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._attempt_path)
            self._reservation_at = now
            self._unlock_attempt(lock)
            return True
        except BaseException:
            self._unlock_attempt(lock)
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            raise

    @staticmethod
    def _unlock_attempt(lock):
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()

    def _budget_limited_state(self):
        return self.state

    def _persist_attempt_metadata(self):
        if self._reservation_at is None:
            return
        self._attempt_path.parent.mkdir(parents=True, exist_ok=True)
        with self._attempt_lock_path.open("a+") as lock:
            self._lock_file(lock)
            try:
                try:
                    with self._attempt_path.open("r", encoding="utf-8") as handle:
                        record = json.load(handle)
                    current_at = datetime.fromisoformat(record["reserved_at"])
                except (FileNotFoundError, OSError, ValueError, KeyError, TypeError):
                    return
                if current_at != self._reservation_at:
                    return
                record.update({
                    "request_state": ("dispatched" if self._request_dispatched
                                      else self._last_attempt),
                    "failure_category": self._failure_category,
                    "http_status": self._http_status,
                })
                temporary = self._attempt_path.with_name(
                    self._attempt_path.name + ".tmp")
                try:
                    with temporary.open("w", encoding="utf-8") as handle:
                        json.dump(record, handle)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temporary, self._attempt_path)
                finally:
                    try:
                        temporary.unlink()
                    except FileNotFoundError:
                        pass
            finally:
                self._unlock_attempt(lock)

    @staticmethod
    def _lock_file(lock):
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)

    @property
    def diagnostics(self):
        category = self._failure_category
        if category in ("connection", "timeout", "http_response"):
            category = "transport"
        elif category == "invalid_tariff":
            category = "validation"
        elif category == "cache_failure":
            category = "cache"
        elif category not in (
            None, "cancelled", "metadata_effective_date",
            "tariff_table_footnote", "freshness_rejection",
        ):
            category = "other"
        return {
            "reservation_at": (self._reservation_at.isoformat()
                               if self._reservation_at else None),
            "request_state": (
                "suppressed" if self._last_attempt == "suppressed" else
                "dispatched" if self._request_dispatched else "not_dispatched"),
            "failure_category": category,
            "http_status": self._http_status,
        }
