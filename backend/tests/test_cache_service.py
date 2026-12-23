import sqlite3
import time
import unittest
from threading import Condition, Event, Thread
from unittest.mock import patch

from backend.services.cache import AppCache

TIMEOUT = 5


class _CountingEvent(Event):
    """An event that reports how many threads are waiting on it."""

    def __init__(self):
        super().__init__()
        self._waiters = 0
        self._changed = Condition()

    def wait(self, timeout=None):
        with self._changed:
            self._waiters += 1
            self._changed.notify_all()
        return super().wait(timeout)

    def wait_for_waiters(self, count):
        with self._changed:
            return self._changed.wait_for(lambda: self._waiters >= count, TIMEOUT)


def _run(function, *args, **kwargs):
    """Run ``function`` in a thread and keep its result or exception."""
    outcome = {}

    def target():
        try:
            outcome["value"] = function(*args, **kwargs)
        except BaseException as error:
            outcome["error"] = error

    thread = Thread(target=target, daemon=True)
    thread.start()
    return thread, outcome


class SingleFlightTest(unittest.TestCase):
    def start_blocked_load(self, cache, key, result=None, error=None, **kwargs):
        """Start a leader whose loader blocks; return its thread, events and call log."""
        started, release, calls = Event(), Event(), []

        def loader():
            calls.append(key)
            started.set()
            self.assertTrue(release.wait(TIMEOUT))
            if error is not None:
                raise error
            return result

        thread, outcome = _run(cache.get_or_set, key, loader, **kwargs)
        self.assertTrue(started.wait(TIMEOUT))
        done = _CountingEvent()
        cache._inflight[key].done = done
        return thread, outcome, release, calls, done

    def join_waiters(self, cache, key, count, done):
        """Start ``count`` callers that must join the flight instead of loading."""

        def unexpected_load():
            raise AssertionError("a waiter ran its own loader")

        waiters = [_run(cache.get_or_set, key, unexpected_load) for _ in range(count)]
        self.assertTrue(done.wait_for_waiters(count))
        return waiters

    def finish(self, *threads):
        for thread in threads:
            thread.join(TIMEOUT)
            self.assertFalse(thread.is_alive())

    def test_concurrent_callers_share_one_load(self):
        cache = AppCache()
        value = {"rows": [1, 2, 3]}
        leader, outcome, release, calls, done = self.start_blocked_load(cache, "photos", value)
        waiters = self.join_waiters(cache, "photos", 7, done)
        release.set()
        self.finish(leader, *(thread for thread, _ in waiters))

        self.assertEqual(calls, ["photos"])
        self.assertIs(outcome["value"], value)
        for _, result in waiters:
            self.assertIs(result["value"], value)
        self.assertIs(cache.get("photos"), value)
        self.assertEqual(cache._inflight, {})

    def test_different_keys_load_in_parallel(self):
        cache = AppCache()
        started = {"first": Event(), "second": Event()}

        def loader(own, other):
            def load():
                started[own].set()
                # Each loader only finishes once the other one is running too.
                if not started[other].wait(TIMEOUT):
                    raise AssertionError("loads of different keys were serialized")
                return own

            return load

        first, first_result = _run(cache.get_or_set, "first", loader("first", "second"))
        second, second_result = _run(cache.get_or_set, "second", loader("second", "first"))
        self.finish(first, second)

        self.assertEqual(first_result["value"], "first")
        self.assertEqual(second_result["value"], "second")
        self.assertEqual(cache._inflight, {})

    def test_loader_error_reaches_every_waiter_and_is_not_cached(self):
        cache = AppCache()
        error = sqlite3.OperationalError("database is locked")
        leader, outcome, release, calls, done = self.start_blocked_load(cache, "photos", error=error)
        waiters = self.join_waiters(cache, "photos", 3, done)
        release.set()
        self.finish(leader, *(thread for thread, _ in waiters))

        self.assertIs(outcome["error"], error)
        copies = [result["error"] for _, result in waiters]
        for copied in copies:
            self.assertIs(type(copied), sqlite3.OperationalError)
            self.assertIsNot(copied, error)
            self.assertIs(copied.__cause__, error)
            self.assertEqual(copied.args, error.args)
        self.assertEqual(len({id(copied) for copied in copies}), len(copies))
        self.assertEqual(calls, ["photos"])
        self.assertEqual(cache._inflight, {})
        self.assertIsNone(cache.get("photos"))
        self.assertEqual(cache.get_or_set("photos", lambda: "reloaded"), "reloaded")

    def test_waiters_share_the_original_error_when_it_cannot_be_copied(self):
        class Uncopyable(Exception):
            def __init__(self, first, second):
                super().__init__(first)
                self.second = second

        cache = AppCache()
        error = Uncopyable("first", "second")
        leader, outcome, release, _, done = self.start_blocked_load(cache, "photos", error=error)
        waiters = self.join_waiters(cache, "photos", 2, done)
        release.set()
        self.finish(leader, *(thread for thread, _ in waiters))

        self.assertIs(outcome["error"], error)
        for _, result in waiters:
            self.assertIs(result["error"], error)
        self.assertEqual(cache._inflight, {})

    def test_waiters_load_again_when_the_leader_is_interrupted(self):
        class Interrupted(BaseException):
            pass

        cache = AppCache()
        leader, outcome, release, _, done = self.start_blocked_load(cache, "photos", error=Interrupted())
        waiter, waiter_result = _run(cache.get_or_set, "photos", lambda: "retried")
        self.assertTrue(done.wait_for_waiters(1))
        release.set()
        self.finish(leader, waiter)

        self.assertIsInstance(outcome["error"], Interrupted)
        self.assertEqual(waiter_result["value"], "retried")
        self.assertEqual(cache.get("photos"), "retried")
        self.assertEqual(cache._inflight, {})

    def test_invalidation_during_a_load_starts_a_new_flight(self):
        for invalidation in ("key", "tags", "clear"):
            with self.subTest(invalidation=invalidation):
                cache = AppCache()
                leader, outcome, release, calls, done = self.start_blocked_load(
                    cache,
                    "photos",
                    "old",
                    tags={"images"},
                )
                [(early, early_result)] = self.join_waiters(cache, "photos", 1, done)
                if invalidation == "key":
                    cache.invalidate_key("photos")
                elif invalidation == "tags":
                    cache.invalidate_tags("images")
                else:
                    cache.clear()
                # A caller after the invalidation must not join the stale flight.
                later = cache.get_or_set("photos", lambda: calls.append("later") or "current", tags={"images"})
                release.set()
                self.finish(leader, early)

                self.assertEqual(later, "current")
                self.assertEqual(calls, ["photos", "later"])
                self.assertEqual(outcome["value"], "old")
                self.assertEqual(early_result["value"], "old")
                self.assertEqual(cache.get("photos"), "current")
                self.assertEqual(cache._inflight, {})

    def test_value_loaded_across_an_invalidation_reaches_waiters_but_is_not_stored(self):
        cache = AppCache()
        leader, outcome, release, _, done = self.start_blocked_load(cache, "photos", "old")
        [(early, early_result)] = self.join_waiters(cache, "photos", 1, done)
        cache.invalidate_key("photos")
        release.set()
        self.finish(leader, early)

        self.assertEqual(early_result["value"], "old")
        self.assertIsNone(cache.get("photos"))
        self.assertEqual(cache._inflight, {})

    def test_nested_load_of_the_same_key_does_not_deadlock(self):
        cache = AppCache()
        inner_calls = []

        def outer():
            return ("outer", cache.get_or_set("photos", lambda: inner_calls.append(1) or "inner"))

        thread, result = _run(cache.get_or_set, "photos", outer)
        self.finish(thread)

        self.assertEqual(result["value"], ("outer", "inner"))
        self.assertEqual(inner_calls, [1])
        self.assertEqual(cache.get("photos"), ("outer", "inner"))
        self.assertEqual(cache._inflight, {})

    def test_crossed_nested_loads_do_not_deadlock(self):
        cache = AppCache()
        leading = {"first": Event(), "second": Event()}
        nested_done = {"first": Event(), "second": Event()}

        def loader(own, other):
            def load():
                leading[own].set()
                if not leading[other].wait(TIMEOUT):
                    raise AssertionError("the other loader never started")
                # Both threads now lead a flight and ask for the other's key.
                nested = cache.get_or_set(other, lambda: f"{other} nested")
                nested_done[own].set()
                if not nested_done[other].wait(TIMEOUT):
                    raise AssertionError("the other nested load blocked")
                return own, nested

            return load

        first, first_result = _run(cache.get_or_set, "first", loader("first", "second"))
        second, second_result = _run(cache.get_or_set, "second", loader("second", "first"))
        self.finish(first, second)

        self.assertEqual(first_result["value"], ("first", "second nested"))
        self.assertEqual(second_result["value"], ("second", "first nested"))
        self.assertEqual(cache._inflight, {})

    def test_waiters_receive_uncacheable_results(self):
        for name, cache, value in (
            ("none", AppCache(), None),
            ("oversized", AppCache(max_entry_bytes=8), "this value is too large to store"),
        ):
            with self.subTest(result=name):
                leader, outcome, release, calls, done = self.start_blocked_load(cache, "photos", value)
                [(waiter, waiter_result)] = self.join_waiters(cache, "photos", 1, done)
                release.set()
                self.finish(leader, waiter)

                self.assertEqual(outcome["value"], value)
                self.assertEqual(waiter_result["value"], value)
                self.assertIsNone(cache.get("photos"))
                self.assertEqual(cache._inflight, {})
                self.assertEqual(cache.get_or_set("photos", lambda: "reloaded"), "reloaded")


class AppCacheTest(unittest.TestCase):
    def test_invalidated_in_flight_load_cannot_overwrite_a_newer_value(self):
        for invalidation in ("key", "tags", "clear"):
            with self.subTest(invalidation=invalidation):
                cache = AppCache()
                captured, release = Event(), Event()

                def load_old_value():
                    captured.set()
                    release.wait(2)
                    return "old"

                worker = Thread(
                    target=cache.get_or_set,
                    args=("photos", load_old_value),
                    kwargs={"tags": {"images"}},
                )
                worker.start()
                try:
                    self.assertTrue(captured.wait(2))
                    if invalidation == "key":
                        cache.invalidate_key("photos")
                    elif invalidation == "tags":
                        cache.invalidate_tags("images")
                    else:
                        cache.clear()
                    cache.get_or_set("photos", lambda: "current", tags={"images"})
                finally:
                    release.set()
                    worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(cache.get("photos"), "current")

    def test_peek_reads_without_computing_counting_or_extending_the_entry(self):
        now = [100.0]
        with patch("backend.services.cache.time.monotonic", lambda: now[0]):
            cache = AppCache(default_ttl_seconds=10, max_bytes=1024 * 1024, max_entries=10)
            self.assertIsNone(cache.peek("missing"))
            cache.set("key", ["value"], tags={"images"})
            now[0] += 9
            self.assertEqual(cache.peek("key"), ["value"])
            now[0] += 2  # A peek does not refresh the lifetime.
            self.assertIsNone(cache.peek("key"))
            cache.set("key", ["value"], tags={"images"})
            cache.invalidate_tags("images")
            self.assertIsNone(cache.peek("key"))
        stats = cache.get_stats()
        self.assertEqual((stats.hits, stats.misses), (0, 0))

    def test_invalidate_tags_removes_only_matching_entries(self):
        cache = AppCache(default_ttl_seconds=60, max_bytes=1024 * 1024, max_entries=10)
        cache.set(("images", 1), {"id": 1}, tags={"images"})
        cache.set(("settings",), {"value": 1}, tags={"settings"})

        removed = cache.invalidate_tags("images")

        self.assertEqual(removed, 1)
        self.assertIsNone(cache.get(("images", 1)))
        self.assertEqual(cache.get(("settings",)), {"value": 1})

    def test_large_entries_are_rejected_when_above_entry_budget(self):
        cache = AppCache(
            default_ttl_seconds=60,
            max_bytes=1024 * 1024,
            max_entries=10,
            max_entry_bytes=8,
        )

        cache.set(("oversized",), "this entry is too large", tags={"images"})

        self.assertIsNone(cache.get(("oversized",)))
        self.assertEqual(cache.get_stats().rejected_entries, 1)

    def test_cache_evicts_oldest_stale_entries_to_stay_within_budget(self):
        cache = AppCache(
            default_ttl_seconds=60,
            max_bytes=90,
            max_entries=10,
            max_entry_bytes=120,
        )

        cache.set(("first",), "a" * 40, tags={"images"})
        cache.set(("second",), "b" * 40, tags={"images"})
        cache.get(("first",))
        cache.set(("third",), "c" * 40, tags={"images"})

        self.assertIsNone(cache.get(("second",)))
        self.assertEqual(cache.get(("first",)), "a" * 40)
        self.assertEqual(cache.get(("third",)), "c" * 40)

    def test_eviction_uses_access_order_when_clock_advances_during_scoring(self):
        cache = AppCache(default_ttl_seconds=60, max_bytes=100, max_entries=2)
        cache.set("older", "a", size_bytes=1)
        cache.set("newer", "b", size_bytes=1)
        cache._entries["older"].last_accessed_at = 100.0
        cache._entries["newer"].last_accessed_at = 101.0
        cache.max_entries = 1

        with patch(
            "backend.services.cache.time.monotonic",
            side_effect=[1000.0, 1000.0, 2000.0, 2000.0],
        ):
            cache._evict_if_needed_locked()

        self.assertEqual(cache.get("newer"), "b")
        self.assertIsNone(cache.get("older"))
        self.assertEqual(cache.get_stats().evictions, 1)

    def test_eviction_ties_prefer_larger_then_older_entry(self):
        for first_size, second_size, first_created, second_created, survivor in (
            (2, 1, 100.0, 100.0, "second"),
            (1, 2, 100.0, 100.0, "first"),
            (1, 1, 100.0, 101.0, "second"),
            (1, 1, 101.0, 100.0, "first"),
        ):
            with self.subTest(
                first_size=first_size,
                second_size=second_size,
                first_created=first_created,
            ):
                cache = AppCache(default_ttl_seconds=60, max_bytes=100, max_entries=2)
                cache.set("first", "a", size_bytes=first_size)
                cache.set("second", "b", size_bytes=second_size)
                cache._entries["first"].last_accessed_at = 200.0
                cache._entries["second"].last_accessed_at = 200.0
                cache._entries["first"].created_at = first_created
                cache._entries["second"].created_at = second_created
                cache.max_entries = 1

                cache._evict_if_needed_locked()

                self.assertEqual(cache.get(survivor), "a" if survivor == "first" else "b")
                self.assertIsNone(cache.get("second" if survivor == "first" else "first"))


class SoftTtlTest(unittest.TestCase):
    """An entry older than the soft TTL is rebuilt for strict callers, served stale to the others."""

    def make(self):
        cache = AppCache(default_ttl_seconds=60)
        calls = []

        def loader():
            calls.append(1)
            return len(calls)

        def get(allow_stale=False, **options):
            return cache.get_or_set_soft(
                "k",
                loader,
                soft_ttl_seconds=options.pop("soft", 10),
                ttl_seconds=60,
                tags={"t"},
                allow_stale=allow_stale,
            )

        return cache, calls, get

    def age(self, cache, seconds):
        cache._entries["k"].created_at -= seconds

    def wait_for_value(self, cache, expected):
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            if cache.peek("k") == expected:
                return
            time.sleep(0.005)
        self.fail("the entry was not refreshed")

    def test_young_entry_is_a_hit_for_everyone(self):
        cache, calls, get = self.make()
        self.assertEqual(get(), 1)
        self.assertEqual((get(), get(allow_stale=True)), (1, 1))
        self.assertEqual(len(calls), 1)

    def test_aged_entry_is_rebuilt_inline_for_strict_callers(self):
        cache, calls, get = self.make()
        get()
        self.age(cache, 11)
        self.assertEqual(get(), 2)
        self.assertEqual(get(), 2)

    def test_aged_entry_is_served_stale_while_one_thread_refreshes_it(self):
        cache, calls, get = self.make()
        get()
        self.age(cache, 11)
        self.assertEqual(get(allow_stale=True), 1)
        self.wait_for_value(cache, 2)
        self.assertEqual(get(allow_stale=True), 2)
        self.assertEqual(len(calls), 2)

    def test_concurrent_stale_readers_start_a_single_refresh(self):
        cache, _, _ = self.make()
        release, started, loads = Event(), Event(), []

        def loader():
            loads.append(1)
            started.set()
            release.wait(TIMEOUT)
            return "new"

        cache.set("k", "old", ttl_seconds=60, tags={"t"})
        self.age(cache, 11)
        results = [
            cache.get_or_set_soft("k", loader, soft_ttl_seconds=10, ttl_seconds=60, allow_stale=True) for _ in range(3)
        ]
        self.assertTrue(started.wait(TIMEOUT))
        self.assertEqual(results, ["old"] * 3)
        release.set()
        self.wait_for_value(cache, "new")
        self.assertEqual(len(loads), 1)

    def test_invalidation_removes_an_aged_entry_so_it_is_never_served_stale(self):
        cache, calls, get = self.make()
        get()
        self.age(cache, 11)
        cache.invalidate_tags("t")
        self.assertEqual(get(allow_stale=True), 2)

    def test_refresh_started_before_an_invalidation_is_not_stored(self):
        cache, _, _ = self.make()
        release = Event()

        def loader():
            release.wait(TIMEOUT)
            return "from before the write"

        cache.set("k", "old", ttl_seconds=60, tags={"t"})
        self.age(cache, 11)
        cache.get_or_set_soft("k", loader, soft_ttl_seconds=10, ttl_seconds=60, tags={"t"}, allow_stale=True)
        cache.invalidate_tags("t")
        release.set()
        deadline = time.monotonic() + TIMEOUT
        while cache._refreshing and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertIsNone(cache.peek("k"))

    def test_a_failing_refresh_keeps_the_stale_entry_and_logs(self):
        cache, _, _ = self.make()

        def loader():
            raise OSError("boom")

        cache.set("k", "old", ttl_seconds=60)
        self.age(cache, 11)
        with self.assertLogs("face_manager.cache", level="WARNING"):
            self.assertEqual(
                cache.get_or_set_soft("k", loader, soft_ttl_seconds=10, ttl_seconds=60, allow_stale=True),
                "old",
            )
            deadline = time.monotonic() + TIMEOUT
            while cache._refreshing and time.monotonic() < deadline:
                time.sleep(0.005)
        self.assertEqual(cache.peek("k"), "old")

    def test_peek_age(self):
        cache, _, get = self.make()
        self.assertIsNone(cache.peek_age("k"))
        get()
        self.age(cache, 5)
        self.assertGreaterEqual(cache.peek_age("k"), 5)


if __name__ == "__main__":
    unittest.main()
