"""Shared in-memory cache utilities for API and storage queries."""

from __future__ import annotations

import copy
import logging
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, Hashable

try:
    import numpy as np
except ModuleNotFoundError:  # pragma: no cover - optional during lightweight tests
    np = None

logger = logging.getLogger("face_manager.cache")

DEFAULT_CACHE_TTL_SECONDS = 5.0
DEFAULT_CACHE_MAX_BYTES = 1536 * 1024 * 1024
DEFAULT_CACHE_MAX_ENTRIES = 4096
DEFAULT_CACHE_MAX_ENTRY_BYTES = 256 * 1024 * 1024


def _read_int_env(name: str, default: int) -> int:
    """Return an integer environment variable or a safe default."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


@dataclass(slots=True)
class CacheEntry:
    """Represent one cached value and its eviction metadata."""

    value: Any
    expires_at: float
    size_bytes: int
    tags: frozenset[str] = field(default_factory=frozenset)
    created_at: float = field(default_factory=time.monotonic)
    last_accessed_at: float = field(default_factory=time.monotonic)
    access_count: int = 0


@dataclass(slots=True)
class CacheStats:
    """Expose aggregate cache statistics for logging and diagnostics."""

    entry_count: int
    total_bytes: int
    hits: int
    misses: int
    evictions: int
    expirations: int
    invalidations: int
    rejected_entries: int


@dataclass(eq=False, slots=True)
class _Flight:
    """One in-progress load that concurrent callers of the same key can join."""

    generation: int
    done: threading.Event = field(default_factory=threading.Event)
    value: Any = None
    error: BaseException | None = None


_LOADING = threading.local()


def _thread_loading_depth() -> int:
    """Return how many cache loaders the current thread is running."""
    return getattr(_LOADING, "depth", 0)


class AppCache:
    """Bounded in-memory cache with TTL, tag invalidation, and byte budgets."""

    def __init__(
        self,
        default_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        max_bytes: int = DEFAULT_CACHE_MAX_BYTES,
        max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
        max_entry_bytes: int = DEFAULT_CACHE_MAX_ENTRY_BYTES,
    ):
        self.default_ttl_seconds = max(0.1, float(default_ttl_seconds))
        self.max_bytes = max(1, int(max_bytes))
        self.max_entries = max(1, int(max_entries))
        self.max_entry_bytes = max(1, int(max_entry_bytes))
        self._entries: dict[Hashable, CacheEntry] = {}
        self._inflight: dict[Hashable, _Flight] = {}
        self._refreshing: set[Hashable] = set()
        self._lock = threading.RLock()
        self._generation = 0
        self._total_bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expirations = 0
        self._invalidations = 0
        self._rejected_entries = 0

    def get(self, key: Hashable) -> Any | None:
        """Return a cached value when present and not expired."""
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            if entry.expires_at <= now:
                self._delete_key(key, entry, reason="expired")
                self._misses += 1
                return None
            entry.last_accessed_at = now
            entry.access_count += 1
            self._hits += 1
            return entry.value

    def peek(self, key: Hashable) -> Any | None:
        """Return a cached value without computing, counting or refreshing it."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry.expires_at <= time.monotonic():
                return None
            return entry.value

    def set(
        self,
        key: Hashable,
        value: Any,
        ttl_seconds: float | None = None,
        tags: set[str] | tuple[str, ...] | None = None,
        size_bytes: int | None = None,
        *,
        _generation: int | None = None,
    ) -> Any:
        """Store one cache entry when it fits within configured budgets."""
        ttl = self.default_ttl_seconds if ttl_seconds is None else max(0.1, float(ttl_seconds))
        computed_size = self.estimate_size_bytes(value) if size_bytes is None else max(0, int(size_bytes))
        if computed_size > self.max_entry_bytes or computed_size > self.max_bytes:
            with self._lock:
                self._rejected_entries += 1
            return value

        entry = CacheEntry(
            value=value,
            expires_at=time.monotonic() + ttl,
            size_bytes=computed_size,
            tags=frozenset(tags or ()),
        )

        with self._lock:
            if _generation is not None and _generation != self._generation:
                return value
            previous = self._entries.pop(key, None)
            if previous is not None:
                self._total_bytes -= previous.size_bytes
            self._entries[key] = entry
            self._total_bytes += entry.size_bytes
            self._prune_expired_locked(time.monotonic())
            self._evict_if_needed_locked()
        return value

    def get_or_set(
        self,
        key: Hashable,
        loader: Callable[[], Any],
        ttl_seconds: float | None = None,
        tags: set[str] | tuple[str, ...] | None = None,
        size_bytes: int | None = None,
    ) -> Any:
        """Load and cache a value when absent, sharing one load per key.

        Concurrent callers for the same key wait for the load already in flight
        instead of repeating it. A flight is joinable only within the cache
        generation it started in, so a caller arriving after an invalidation
        loads again, and a value loaded across an invalidation is handed to the
        callers that joined before it but never stored. A loader error reaches
        every waiter of that flight (as a copy of the same type, chained to the
        original) and is never cached.

        Loaders and waits run outside the cache lock. A thread that is running a
        loader never waits for another flight (it loads nested keys itself), so
        nested cached calls cannot deadlock. Loaders must not wait for the
        request threadpool or the event loop, and callers must not mutate the
        returned value: concurrent callers share the same object.
        """
        loading = _thread_loading_depth()
        while True:
            with self._lock:
                cached = self.get(key)
                if cached is not None:
                    return cached
                generation = self._generation
                flight = self._inflight.get(key)
                join = flight is not None and flight.generation == generation and not loading
                if not join:
                    flight = _Flight(generation)
                    # A nested load never displaces the flight of an outer load.
                    if not loading or key not in self._inflight:
                        self._inflight[key] = flight
            if join:
                flight.done.wait()
                if flight.error is None:
                    return flight.value
                if isinstance(flight.error, Exception):
                    waiter_error = self._waiter_error(flight.error)
                    if waiter_error is flight.error:
                        raise waiter_error
                    raise waiter_error from flight.error
                # The leader was interrupted (for example by SystemExit): load anew.
                continue
            return self._lead_flight(key, flight, loader, ttl_seconds, tags, size_bytes)

    def peek_age(self, key: Hashable) -> float | None:
        """Return the seconds since an unexpired entry was stored, without touching it."""
        with self._lock:
            entry = self._entries.get(key)
            now = time.monotonic()
            if entry is None or entry.expires_at <= now:
                return None
            return now - entry.created_at

    def generation(self) -> int:
        """Return the invalidation counter (it changes with every invalidation)."""
        with self._lock:
            return self._generation

    def get_or_set_soft(
        self,
        key: Hashable,
        loader: Callable[[], Any],
        *,
        soft_ttl_seconds: float,
        ttl_seconds: float,
        tags: set[str] | tuple[str, ...] | None = None,
        size_bytes: int | None = None,
        allow_stale: bool = False,
    ) -> Any:
        """Like ``get_or_set`` with a soft age limit inside the hard TTL.

        An entry older than ``soft_ttl_seconds`` (but not expired and not
        invalidated, so it was correct when its tags were last touched) is
        handed out by callers that pass ``allow_stale`` while one background
        thread rebuilds it. Other callers treat it as missing and load afresh.
        An invalidation always removes the entry, so stale data never outlives
        a write that tags it.
        """
        start_refresh = False
        with self._lock:
            entry = self._entries.get(key)
            now = time.monotonic()
            if entry is not None and entry.expires_at > now:
                soft_expired = now - entry.created_at > soft_ttl_seconds
                if not soft_expired or allow_stale:
                    entry.last_accessed_at = now
                    entry.access_count += 1
                    self._hits += 1
                    if soft_expired and key not in self._refreshing:
                        self._refreshing.add(key)
                        start_refresh = True
                        generation = self._generation
                    value = entry.value
                else:
                    self._delete_key(key, entry, reason="expired")
                    entry = None
            else:
                entry = None
        if entry is not None:
            if start_refresh:
                threading.Thread(
                    target=self._refresh,
                    args=(key, loader, generation, ttl_seconds, tags, size_bytes),
                    name="cache-refresh",
                    daemon=True,
                ).start()
            return value
        return self.get_or_set(key, loader, ttl_seconds=ttl_seconds, tags=tags, size_bytes=size_bytes)

    def _refresh(self, key, loader, generation, ttl_seconds, tags, size_bytes) -> None:
        try:
            value = loader()
            self.set(key, value, ttl_seconds=ttl_seconds, tags=tags, size_bytes=size_bytes, _generation=generation)
        except Exception:
            # The stale entry keeps serving until it expires; the next request retries.
            logger.warning("Could not refresh cache entry %r", key, exc_info=True)
        finally:
            with self._lock:
                self._refreshing.discard(key)

    @staticmethod
    def _waiter_error(error: Exception) -> Exception:
        """Return a private copy of the leader's error for one waiter.

        Raising the shared instance in several threads would let each raise
        append to its traceback and chain. Exceptions that cannot be copied
        are shared as a fallback.
        """
        try:
            return copy.copy(error).with_traceback(None)
        except Exception:
            return error

    def _lead_flight(
        self,
        key: Hashable,
        flight: "_Flight",
        loader: Callable[[], Any],
        ttl_seconds: float | None,
        tags: set[str] | tuple[str, ...] | None,
        size_bytes: int | None,
    ) -> Any:
        _LOADING.depth = _thread_loading_depth() + 1
        try:
            value = loader()
            flight.value = value
            return self.set(
                key,
                value,
                ttl_seconds=ttl_seconds,
                tags=tags,
                size_bytes=size_bytes,
                _generation=flight.generation,
            )
        except BaseException as error:
            flight.error = error
            raise
        finally:
            _LOADING.depth -= 1
            with self._lock:
                if self._inflight.get(key) is flight:
                    del self._inflight[key]
            flight.done.set()

    def invalidate_key(self, key: Hashable) -> None:
        """Remove one cached entry if it exists."""
        with self._lock:
            self._generation += 1
            entry = self._entries.pop(key, None)
            if entry is None:
                return
            self._total_bytes -= entry.size_bytes
            self._invalidations += 1

    def invalidate_tags(self, *tags: str) -> int:
        """Remove every entry containing any requested tag."""
        wanted = {tag for tag in tags if tag}
        if not wanted:
            return 0
        with self._lock:
            self._generation += 1
            matching_keys = [
                key for key, entry in self._entries.items() if entry.tags.intersection(wanted)
            ]
            for key in matching_keys:
                entry = self._entries.pop(key)
                self._total_bytes -= entry.size_bytes
                self._invalidations += 1
            return len(matching_keys)

    def prune_expired(self) -> int:
        """Remove expired entries and return the number removed."""
        with self._lock:
            return self._prune_expired_locked(time.monotonic())

    def clear(self) -> None:
        """Remove every cached entry."""
        with self._lock:
            self._generation += 1
            removed = len(self._entries)
            self._entries.clear()
            self._total_bytes = 0
            self._invalidations += removed

    def get_stats(self) -> CacheStats:
        """Return a snapshot of cache health metrics."""
        with self._lock:
            return CacheStats(
                entry_count=len(self._entries),
                total_bytes=self._total_bytes,
                hits=self._hits,
                misses=self._misses,
                evictions=self._evictions,
                expirations=self._expirations,
                invalidations=self._invalidations,
                rejected_entries=self._rejected_entries,
            )

    def _prune_expired_locked(self, now: float) -> int:
        removed = 0
        expired = [
            (key, entry)
            for key, entry in self._entries.items()
            if entry.expires_at <= now
        ]
        for key, entry in expired:
            self._delete_key(key, entry, reason="expired")
            removed += 1
        return removed

    def _evict_if_needed_locked(self) -> None:
        while self._entries and (
            self._total_bytes > self.max_bytes or len(self._entries) > self.max_entries
        ):
            key, entry = max(
                self._entries.items(),
                key=lambda item: self._eviction_score(item[1]),
            )
            self._delete_key(key, entry, reason="evicted")

    @staticmethod
    def _eviction_score(entry: CacheEntry) -> tuple[float, int, float]:
        return (-entry.last_accessed_at, entry.size_bytes, -entry.created_at)

    def _delete_key(self, key: Hashable, entry: CacheEntry, reason: str) -> None:
        self._entries.pop(key, None)
        self._total_bytes -= entry.size_bytes
        if reason == "expired":
            self._expirations += 1
        elif reason == "evicted":
            self._evictions += 1

    @classmethod
    def estimate_size_bytes(cls, value: Any, seen: set[int] | None = None) -> int:
        """Estimate the in-memory footprint of one cached value."""
        if seen is None:
            seen = set()
        object_id = id(value)
        if object_id in seen:
            return 0
        seen.add(object_id)

        if value is None:
            return 0
        if np is not None and isinstance(value, np.ndarray):
            return int(value.nbytes)
        if isinstance(value, (bytes, bytearray, memoryview)):
            return len(value)
        if isinstance(value, str):
            return len(value.encode("utf-8"))
        if isinstance(value, sqlite3.Row):
            size = sys.getsizeof(value)
            for key in value.keys():
                size += cls.estimate_size_bytes(key, seen)
                size += cls.estimate_size_bytes(value[key], seen)
            return size
        if isinstance(value, Mapping):
            size = sys.getsizeof(value)
            for key, item in value.items():
                size += cls.estimate_size_bytes(key, seen)
                size += cls.estimate_size_bytes(item, seen)
            return size
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            size = sys.getsizeof(value)
            for item in value:
                size += cls.estimate_size_bytes(item, seen)
            return size
        if isinstance(value, AbstractSet):
            size = sys.getsizeof(value)
            for item in value:
                size += cls.estimate_size_bytes(item, seen)
            return size
        if hasattr(value, "__dict__"):
            return sys.getsizeof(value) + cls.estimate_size_bytes(vars(value), seen)
        return sys.getsizeof(value)


app_cache = AppCache(
    default_ttl_seconds=float(
        os.getenv("FACE_MANAGER_CACHE_TTL_SECONDS", str(DEFAULT_CACHE_TTL_SECONDS))
    ),
    max_bytes=_read_int_env("FACE_MANAGER_CACHE_MAX_BYTES", DEFAULT_CACHE_MAX_BYTES),
    max_entries=_read_int_env("FACE_MANAGER_CACHE_MAX_ENTRIES", DEFAULT_CACHE_MAX_ENTRIES),
    max_entry_bytes=_read_int_env(
        "FACE_MANAGER_CACHE_MAX_ENTRY_BYTES",
        DEFAULT_CACHE_MAX_ENTRY_BYTES,
    ),
)
