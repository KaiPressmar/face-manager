"""Shortcuts that make the first reads of a large library fast must not change results."""

import os
import random
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import filename_format, image_listing, library_data_generation, location_aliases, storage
from backend.services import startup_read_warmup
from backend.tests.test_location_aliases import AliasLibraryCase


class NameShortcutTest(unittest.TestCase):
    """``_extract_trailing_person_names`` leaves early, with the result of the full parse."""

    NAMES = ("Anna", "Kai", "Straße", "ÅSA", "Zoë", "Zoë", "İlker", "Max")
    WORDS = ("IMG", "2026", "Urlaub", "und", "strasse", "STRASSE", "åsa", "kai", ",", "-", "_")

    def stems(self, count=4000):
        rng = random.Random(7)
        for _ in range(count):
            parts = [rng.choice(self.WORDS + self.NAMES) for _ in range(rng.randrange(1, 6))]
            yield rng.choice((" ", "_", ", ", "-")).join(parts)

    def test_early_exit_never_changes_the_parse(self):
        rng = random.Random(11)
        checked = early = 0
        for stem in self.stems():
            detected = rng.sample(self.NAMES, rng.randrange(0, 3))
            short = rng.sample(self.NAMES, rng.randrange(0, 2))
            library = rng.sample(self.NAMES, 4)
            quick = filename_format._extract_trailing_person_names(
                stem,
                detected,
                " ",
                ", ",
                expected_names=detected,
                short_names=short,
                library_names=library,
            )
            with patch.object(filename_format, "_names_occur_in", return_value=True):
                full = filename_format._extract_trailing_person_names(
                    stem,
                    detected,
                    " ",
                    ", ",
                    expected_names=detected,
                    short_names=short,
                    library_names=library,
                )
            self.assertEqual(quick, full, (stem, detected, short))
            checked += 1
            early += not filename_format._names_occur_in(filename_format._nfc(stem), detected, short)
        self.assertGreater(early, 200)  # The shortcut is exercised, not only the fall-through.
        self.assertGreater(checked - early, 200)

    def test_blank_names_never_count_as_occurring(self):
        self.assertFalse(filename_format._names_occur_in("abc", ["", "  "], None))
        self.assertTrue(filename_format._names_occur_in("abc ÄÖ", ["äö"]))
        self.assertTrue(filename_format._names_occur_in("Strasse", ["Straße"]))  # Full case folding: ß -> ss
        self.assertFalse(filename_format._names_occur_in("Strase", ["Straße"]))


class CanonicalDirectoryMemoTest(AliasLibraryCase):
    def setUp(self):
        super().setUp()
        location_aliases.clear_canonical_directory_memo()
        self.addCleanup(location_aliases.clear_canonical_directory_memo)

    def test_read_paths_resolve_a_folder_once_per_ttl(self):
        photo = self.alias_of(self.real / "a.jpg")
        with patch.object(os.path, "realpath", wraps=os.path.realpath) as realpath:
            first = location_aliases.canonical_location_path(str(photo), memoized=True)
            after_first = realpath.call_count
            second = location_aliases.canonical_location_path(str(photo), memoized=True)
        self.assertEqual(first, second)
        self.assertEqual(first, str(self.real / "a.jpg"))
        self.assertGreaterEqual(after_first, 1)
        self.assertEqual(realpath.call_count, after_first)

    def test_sibling_folders_are_resolved_below_their_resolved_parent(self):
        for name in ("x", "y", "z"):
            (self.real / name).mkdir()
        location_aliases.memoized_canonical_directory(str(self.alias_of(self.real)))
        with patch.object(os.path, "realpath", wraps=os.path.realpath) as realpath:
            resolved = [
                location_aliases.memoized_canonical_directory(str(self.alias_of(self.real / n)))
                for n in ("x", "y", "z")
            ]
        self.assertEqual(resolved, [str(self.real / n) for n in ("x", "y", "z")])
        self.assertEqual(realpath.call_count, 0)

    def test_a_folder_that_is_itself_a_link_is_followed(self):
        target = self.real / "target"
        target.mkdir()
        link = self.real / "link"
        link.symlink_to(target, target_is_directory=True)
        self.assertEqual(location_aliases.memoized_canonical_directory(str(link)), str(target))
        self.assertEqual(location_aliases.memoized_canonical_directory(str(self.alias_of(link))), str(target))

    def test_writers_and_the_default_always_resolve_afresh(self):
        photo = self.alias_of(self.real / "a.jpg")
        with patch.object(os.path, "realpath", wraps=os.path.realpath) as realpath:
            location_aliases.canonical_location_path(str(photo))
            location_aliases.canonical_location_path(str(photo))
            location_aliases.alias_location_winners([(1, 1, str(photo)), (2, 1, str(self.real / "a.jpg"))])
            location_aliases.alias_location_winners([(1, 1, str(photo)), (2, 1, str(self.real / "a.jpg"))])
        self.assertEqual(realpath.call_count, 6)

    def test_memo_expires_so_a_changed_symlink_is_seen(self):
        directory = str(self.alias_of(self.real))
        self.assertEqual(location_aliases.memoized_canonical_directory(directory), str(self.real))
        other = self.root / "other"
        other.mkdir()
        self.alias.unlink()
        self.alias.symlink_to(other, target_is_directory=True)
        self.assertEqual(location_aliases.memoized_canonical_directory(directory), str(self.real))
        with patch.object(location_aliases, "CANONICAL_MEMO_TTL_SECONDS", 0.0):
            location_aliases.clear_canonical_directory_memo()
            location_aliases.memoized_canonical_directory(directory)
            time.sleep(0.005)
            self.assertEqual(
                location_aliases.memoized_canonical_directory(directory),
                str(other / "media"),
            )

    def test_reader_helpers_use_the_memo_and_the_alias_result_is_unchanged(self):
        photo = self.real / "a.jpg"
        locations = [(1, 1, str(self.alias_of(photo))), (2, 1, str(photo))]
        self.assertEqual(location_aliases.alias_location_ids(locations), {1})
        with patch.object(os.path, "realpath", wraps=os.path.realpath) as realpath:
            self.assertEqual(location_aliases.alias_location_ids(locations), {1})
        self.assertEqual(realpath.call_count, 0)


class LibraryGenerationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(schema, "DB_PATH", str(Path(self.directory.name) / "database.sqlite"))
        patcher.start()
        self.addCleanup(patcher.stop)
        window = patch.object(library_data_generation, "_RACY_WINDOW_NS", 100_000_000)
        window.start()
        self.addCleanup(window.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)

    def settle(self):
        time.sleep(0.12)

    def add_photo(self, name):
        with closing(schema.get_conn()) as conn:
            path = str(Path(self.directory.name) / name)
            image_id = conn.execute(
                "INSERT INTO image(path,directory,filename,processed_at) VALUES (?,?,?,CURRENT_TIMESTAMP)",
                (path, self.directory.name, name),
            ).lastrowid
            conn.execute(
                "INSERT INTO image_location(image_id,path,directory,filename,created_at) VALUES (?,?,?,?,?)",
                (image_id, path, self.directory.name, name, "2026-01-01T00:00:00"),
            )
            conn.commit()
        return image_id

    def test_every_commit_changes_the_fingerprint_and_a_fresh_write_is_not_trusted(self):
        self.add_photo("a.jpg")
        self.settle()
        before = library_data_generation.library_data_generation()
        self.assertIsNotNone(before)
        self.assertEqual(library_data_generation.library_data_generation(), before)
        self.add_photo("b.jpg")
        self.assertIsNone(library_data_generation.library_data_generation())  # Too young to trust.
        self.settle()
        self.assertNotEqual(library_data_generation.library_data_generation(), before)

    def test_unfiltered_pages_are_cached_for_longer_but_see_writers_that_do_not_invalidate(self):
        self.add_photo("a.jpg")
        self.settle()
        first = image_listing.list_images_page(all_photos=True, limit=10)
        hits = storage.app_cache.get_stats().hits
        self.assertEqual(image_listing.list_images_page(all_photos=True, limit=10)[1], first[1])
        self.assertGreater(storage.app_cache.get_stats().hits, hits)  # Second call is a cache hit.

        self.add_photo("b.jpg")  # No invalidate_image_query_cache(), like geo, favorites or backfill.
        self.settle()
        self.assertEqual(image_listing.list_images_page(all_photos=True, limit=10)[1], 2)
        self.assertEqual(image_listing.list_available_image_persons(), [])

    def test_a_page_read_right_after_a_write_keeps_the_short_lifetime(self):
        self.add_photo("a.jpg")
        with patch.object(image_listing.app_cache, "get_or_set", wraps=image_listing.app_cache.get_or_set) as cached:
            image_listing.list_images_page(all_photos=True, limit=10)
        self.assertEqual(cached.call_args.kwargs["ttl_seconds"], storage.QUERY_CACHE_TTL_SECONDS)
        self.settle()
        with patch.object(image_listing.app_cache, "get_or_set", wraps=image_listing.app_cache.get_or_set) as cached:
            image_listing.list_images_page(all_photos=True, limit=10)
            image_listing.list_images_page(all_photos=True, limit=10, search="a")
        self.assertEqual(
            [call.kwargs["ttl_seconds"] for call in cached.call_args_list],
            [image_listing.DEFAULT_PAGE_CACHE_TTL_SECONDS, storage.QUERY_CACHE_TTL_SECONDS],
        )


class StartupReadWarmupTest(unittest.TestCase):
    def test_every_step_runs_and_a_failing_step_does_not_stop_the_others(self):
        ran = []

        def broken():
            raise OSError("no disk")

        steps = (("a", broken), ("b", lambda: ran.append("b")))
        with self.assertLogs("face_manager.startup_read_warmup", level="WARNING"):
            self.assertEqual(startup_read_warmup.warm_startup_reads(steps), 1)
        self.assertEqual(ran, ["b"])

    def test_default_steps_fill_the_caches_the_pages_read(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "database.sqlite")):
                storage.app_cache.clear()
                self.addCleanup(storage.app_cache.clear)
                schema.init_db(scan_sources=False)
                self.assertEqual(startup_read_warmup.warm_startup_reads(), len(startup_read_warmup.STEPS))
                hits = storage.app_cache.get_stats().hits
                storage.build_folder_tree()
                image_listing.list_images_page(all_photos=True, limit=120)
                self.assertEqual(storage.app_cache.get_stats().hits, hits + 2)


if __name__ == "__main__":
    unittest.main()
