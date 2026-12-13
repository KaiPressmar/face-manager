"""Pages and the count may use an aged candidate list; preview and apply never do."""

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import filename_rename, storage


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        patcher = patch.object(schema, "DB_PATH", str(self.root / "database.sqlite"))
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db()
        self.photo = self.root / "IMG_1.jpg"
        self.photo.touch()
        with closing(schema.get_conn()) as conn:
            self.person = conn.execute("INSERT INTO person(name) VALUES ('Kai')").lastrowid
            cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (self.person,)).lastrowid
            image = conn.execute(
                "INSERT INTO image(path,directory,filename) VALUES (?,?,?)",
                (str(self.photo), str(self.root), "IMG_1.jpg"),
            ).lastrowid
            conn.execute("INSERT INTO face(image_id,cluster_id) VALUES (?,?)", (image, cluster))
            conn.execute(
                "INSERT INTO image_location(image_id,path,directory,filename) VALUES (?,?,?,?)",
                (image, str(self.photo), str(self.root), "IMG_1.jpg"),
            )
            conn.commit()
        self.addCleanup(self.wait_for_background_work)  # Runs before the folder is removed.

    def wait_for_background_work(self):
        deadline = time.monotonic() + 5
        while (filename_rename._background_builds or storage.app_cache._refreshing) and time.monotonic() < deadline:
            time.sleep(0.01)

    def rename_person(self, name, *, invalidate):
        with closing(schema.get_conn()) as conn:
            conn.execute("UPDATE person SET name = ? WHERE id = ?", (name, self.person))
            conn.commit()
        if invalidate:
            storage.invalidate_image_query_cache()

    def proposed_names(self, result):
        return [Path(item["target_path"]).name for item in result["items"]]

    def age_the_list(self):
        patcher = patch.object(filename_rename, "RENAME_CANDIDATE_CACHE_TTL_SECONDS", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        time.sleep(0.01)

    def wait_for_refresh(self, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            spec = filename_rename._candidate_list_spec(None, [], [], "date", "desc")
            cached = storage.app_cache.peek(spec.cache_key)
            if cached and cached[0]["proposed_filename"] == expected:
                return
            time.sleep(0.01)
        self.fail("the aged list was not rebuilt in the background")


class StaleCandidateListTest(LibraryCase):
    def test_person_renamed_with_a_cached_list_preview_and_apply_use_the_new_name(self):
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)  # Caches the list.
        self.rename_person("Kai Neu", invalidate=True)

        preview = filename_rename.preview_image_location_renames(rename_all=True)
        self.assertEqual(self.proposed_names(preview), ["IMG_1 Kai Neu.jpg"])
        result = filename_rename.rename_image_locations_to_match_people(rename_all=True)
        self.assertEqual(len(result["renamed"]), 1)
        self.assertTrue((self.root / "IMG_1 Kai Neu.jpg").exists())
        self.assertFalse((self.root / "IMG_1 Kai.jpg").exists())

    def test_aged_list_is_served_to_the_count_and_pages_but_never_to_preview_or_apply(self):
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)
        self.rename_person("Kai Neu", invalidate=False)  # No tag was touched: the entry is merely old.
        self.age_the_list()

        # Counts and pages answer at once from the aged list (the old name) ...
        page, total = filename_rename.list_filename_rename_candidates(limit=10)
        self.assertEqual((total, page[0]["proposed_filename"]), (1, "IMG_1 Kai.jpg"))
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)
        self.wait_for_refresh("IMG_1 Kai Neu.jpg")  # ... while one thread rebuilds it.

        # Preview and apply never see an aged list, also when no refresh has happened yet.
        storage.app_cache.clear()
        self.rename_person("Kai", invalidate=False)
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)
        self.rename_person("Kai Zwei", invalidate=False)
        self.age_the_list()
        preview = filename_rename.preview_image_location_renames(rename_all=True)
        self.assertEqual(self.proposed_names(preview), ["IMG_1 Kai Zwei.jpg"])
        applied = filename_rename.rename_image_locations_to_match_people(rename_all=True)
        self.assertEqual(len(applied["renamed"]), 1)
        self.assertTrue((self.root / "IMG_1 Kai Zwei.jpg").exists())

    def test_an_invalidation_is_never_answered_from_an_aged_list(self):
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)
        self.age_the_list()
        self.rename_person("Kai Neu", invalidate=True)
        page, _ = filename_rename.list_filename_rename_candidates(limit=10)
        self.assertEqual(page[0]["proposed_filename"], "IMG_1 Kai Neu.jpg")


class NonBlockingCountTest(LibraryCase):
    def wait_exact(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            total, exact = filename_rename.count_filename_rename_candidates_nowait()
            if exact:
                return total
            time.sleep(0.01)
        self.fail("the count never became exact")

    def test_first_answer_is_inexact_and_the_build_runs_in_the_background(self):
        filename_rename._last_known_totals.clear()
        total, exact = filename_rename.count_filename_rename_candidates_nowait()
        self.assertEqual((total, exact), (None, False))
        self.assertEqual(self.wait_exact(), 1)

    def test_after_an_invalidation_the_last_known_total_is_returned_while_it_rebuilds(self):
        self.assertEqual(self.wait_exact(), 1)
        self.rename_person("Kai Neu", invalidate=True)
        total, exact = filename_rename.count_filename_rename_candidates_nowait()
        self.assertEqual(total, 1)
        self.assertFalse(exact)
        self.assertEqual(self.wait_exact(), 1)

    def test_an_aged_list_counts_as_exact_and_refreshes(self):
        self.assertEqual(self.wait_exact(), 1)
        self.age_the_list()
        self.assertEqual(filename_rename.count_filename_rename_candidates_nowait(), (1, True))


if __name__ == "__main__":
    unittest.main()
