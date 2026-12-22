import os
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from backend.db import schema
from backend.services import filename_rename, storage
from backend.services.filename_format import build_person_filename_preview
from backend.tests import test_location_aliases


class FilenameRenamePreviewTest(unittest.TestCase):
    def test_windows_preview_shortens_by_whole_names_and_keeps_the_extension(self):
        stem = "x" * 247
        names = ["A😀", "Regina"]
        options = {"block_separator": "_", "joiner": ", ", "filename_limit": 255}
        with patch("backend.services.filename_format.os.name", "nt"):
            preview = build_person_filename_preview(f"{stem}.jpg", names, **options)
            self.assertEqual(preview["proposed_filename"], f"{stem}_A😀.jpg")
            self.assertEqual(preview["omitted_person_count"], 1)
            self.assertIsNone(preview["validation_error"])
            self.assertIsNone(build_person_filename_preview(preview["proposed_filename"], names, **options))

            overflow = build_person_filename_preview(f"{stem}y.jpg", names, **options)
            self.assertEqual(overflow["validation_error"], "filename_too_long")

    def test_formatted_names_are_recognized_on_the_next_rename(self):
        for separator, joiner in (("_", " und "), ("_", ""), ("", " und ")):
            with self.subTest(separator=separator, joiner=joiner):
                preview = build_person_filename_preview(
                    "Sommerurlaub.jpg",
                    ["Kai", "Regina"],
                    block_separator=separator,
                    joiner=joiner,
                )
                self.assertIsNone(
                    build_person_filename_preview(
                        preview["proposed_filename"],
                        ["Kai", "Regina"],
                        block_separator=separator,
                        joiner=joiner,
                    )
                )

    def test_parenthesis_in_base_filename_is_preserved(self):
        preview = build_person_filename_preview(
            "Test (1) Kai.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], ["Kai"])
        self.assertEqual(preview["proposed_filename"], "Test (1) Kai, Regina.jpg")

    def test_detected_name_inside_base_filename_is_not_replaced(self):
        preview = build_person_filename_preview(
            "Kai's Geburtstag.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], [])
        self.assertEqual(preview["proposed_filename"], "Kai's Geburtstag Kai, Regina.jpg")

    def test_existing_suffix_with_wrong_order_is_normalized(self):
        preview = build_person_filename_preview(
            "Kai's Geburtstag Regina, Kai.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], ["Regina", "Kai"])
        self.assertEqual(preview["proposed_filename"], "Kai's Geburtstag Kai, Regina.jpg")

    def test_existing_suffix_with_subset_is_extended(self):
        preview = build_person_filename_preview(
            "Kai's Geburtstag Regina.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], ["Regina"])
        self.assertEqual(preview["proposed_filename"], "Kai's Geburtstag Kai, Regina.jpg")

    def test_existing_suffix_with_single_matching_name_is_extended(self):
        preview = build_person_filename_preview(
            "Kai's Geburtstag Kai.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], ["Kai"])
        self.assertEqual(preview["proposed_filename"], "Kai's Geburtstag Kai, Regina.jpg")

    def test_existing_suffix_with_multiple_spaces_is_cleaned_up(self):
        preview = build_person_filename_preview(
            "Kai's Geburtstag Kai   Regina.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], ["Kai", "Regina"])
        self.assertEqual(preview["proposed_filename"], "Kai's Geburtstag Kai, Regina.jpg")

    def test_existing_suffix_without_space_after_delimiter_is_cleaned_up(self):
        preview = build_person_filename_preview(
            "Kai's Geburtstag Kai,Regina.jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], ["Kai", "Regina"])
        self.assertEqual(preview["proposed_filename"], "Kai's Geburtstag Kai, Regina.jpg")

    def test_non_person_trailing_text_is_not_treated_as_suffix(self):
        preview = build_person_filename_preview(
            "Test (1).jpg",
            ["Kai", "Regina"],
            block_separator=" ",
            joiner=", ",
        )

        self.assertEqual(preview["current_suffix_person_names"], [])
        self.assertEqual(preview["proposed_filename"], "Test (1) Kai, Regina.jpg")


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(os.name == "nt", "Symlink aliases need POSIX symlinks")
class FilenameRenamePrefixPageTest(test_location_aliases.AliasLibraryCase):
    """The first page is cut from an exact ordered prefix of the full list."""

    PHOTOS = 40

    def setUp(self):
        super().setUp()
        with closing(schema.get_conn()) as conn:
            person = conn.execute("INSERT INTO person(name) VALUES ('Kai')").lastrowid
            self.cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
            for index in range(self.PHOTOS):
                # Seven distinct days: many ties, also across any window boundary.
                self.photo(conn, f"photo-{index:03d}.jpg", f"2026-02-{index % 7 + 1:02d}T00:00:00")
            conn.commit()
        small = [
            patch.object(filename_rename, "_PREFIX_CHUNK", 4),
            patch.object(filename_rename, "_PREFIX_SLACK", 2),
        ]
        for patcher in small:
            patcher.start()
            self.addCleanup(patcher.stop)

    def photo(self, conn, name, created, *, aliases=(), folder=None, missing=False):
        directory = folder or self.real
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        if not missing:
            path.touch()
        image_id = conn.execute(
            "INSERT INTO image(path,directory,filename) VALUES (?,?,?)",
            (str(path), str(directory), name),
        ).lastrowid
        conn.execute("INSERT INTO face(image_id,cluster_id) VALUES (?,?)", (image_id, self.cluster))
        locations = [(self.alias_of(path), when) for when in aliases] + [(path, created)]
        for location, when in locations:
            conn.execute(
                "INSERT INTO image_location(image_id,path,directory,filename,created_at) VALUES (?,?,?,?,?)",
                (image_id, str(location), str(location.parent), location.name, when),
            )
        return image_id

    def spec(self, direction="desc", folders=None):
        return filename_rename._candidate_list_spec(None, folders, [], "date", direction)

    def assert_prefix_is_head(self, spec, offsets, limit=5):
        storage.app_cache.clear()
        with patch.object(filename_rename, "_fetch_filename_rename_candidate_rows") as full_scan:
            pages = {offset: filename_rename._filename_rename_prefix_page(spec, limit, offset) for offset in offsets}
        full_scan.assert_not_called()
        full = filename_rename._cached_candidate_list(spec)
        for offset, page in pages.items():
            self.assertIsNotNone(page, offset)
            self.assertEqual(page, full[offset : offset + limit], offset)
        return full

    def test_prefix_equals_the_head_of_the_full_list_in_both_directions(self):
        for direction in ("desc", "asc"):
            with self.subTest(direction=direction):
                full = self.assert_prefix_is_head(self.spec(direction), (0, 1, 7, 13, 25))
                self.assertEqual(len(full), self.PHOTOS)

    def test_alias_pair_straddling_the_window_keeps_one_candidate(self):
        with closing(schema.get_conn()) as conn:
            # The alias sorts into the first window; its real location is the oldest row.
            near = self.photo(conn, "straddle-a.jpg", "2025-01-01T00:00:00", aliases=("2026-03-01T00:00:00",))
            # The real location is the newest row; its alias is the oldest.
            far = self.photo(conn, "straddle-b.jpg", "2026-03-02T00:00:00", aliases=("2024-01-01T00:00:00",))
            conn.commit()
        for direction in ("desc", "asc"):
            full = self.assert_prefix_is_head(self.spec(direction), (0, 3, 12, 30), limit=5)
            self.assertEqual([item["image_id"] for item in full].count(near), 1)
            self.assertEqual([item["image_id"] for item in full].count(far), 1)
            real_paths = {str(self.real / "straddle-a.jpg"), str(self.real / "straddle-b.jpg")}
            self.assertTrue(real_paths <= {item["path"] for item in full})

    def test_missing_files_and_folder_filters_match_the_full_list(self):
        sub = self.real / "sub"
        with closing(schema.get_conn()) as conn:
            for index in range(12):
                self.photo(
                    conn,
                    f"sub-{index}.jpg",
                    f"2026-04-{index % 3 + 1:02d}T00:00:00",
                    folder=sub,
                    missing=index % 4 == 0,
                )
            conn.commit()
        full = self.assert_prefix_is_head(self.spec(), (0, 5), limit=5)
        self.assertFalse([item for item in full if item["path"].endswith(("sub-0.jpg", "sub-4.jpg"))])
        scoped = self.assert_prefix_is_head(self.spec(folders=[str(sub)]), (0, 4), limit=4)
        self.assertEqual(len(scoped), 9)

    def test_undated_locations_or_deep_pages_use_the_full_list(self):
        with closing(schema.get_conn()) as conn:
            self.photo(conn, "undated.jpg", None)
            conn.commit()
        storage.app_cache.clear()
        # Fewer dated rows than the window needs: undated rows sort last, so no exact head.
        self.assertIsNone(filename_rename._filename_rename_prefix_page(self.spec(), 5, self.PHOTOS - 2))
        with patch.object(filename_rename, "_PREFIX_MAX_ROWS", 10):
            self.assertIsNone(filename_rename._filename_rename_prefix_page(self.spec(), 5, 8))
        folder_spec = filename_rename._candidate_list_spec(None, None, [], "folder", "desc")
        self.assertIsNone(filename_rename._filename_rename_prefix_page(folder_spec, 5, 0))

    def test_cold_first_page_has_no_total_and_builds_the_full_list_once_in_the_background(self):
        storage.app_cache.clear()
        spec = self.spec()
        builds = []
        original = filename_rename._cached_candidate_list

        def counting(value, **options):
            builds.append(value)
            return original(value, **options)

        with patch.object(filename_rename, "_cached_candidate_list", counting):
            page, total = filename_rename.list_filename_rename_candidates(limit=5, offset=0, allow_prefix=True)
            again, _ = filename_rename.list_filename_rename_candidates(limit=5, offset=0, allow_prefix=True)
            deadline = time.monotonic() + 5
            while storage.app_cache.peek(spec.cache_key) is None and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertIsNone(total)
        self.assertEqual(len(page), 5)
        self.assertEqual(again, page)
        self.assertIsNotNone(storage.app_cache.peek(spec.cache_key))
        self.assertLessEqual(len(builds), 2)  # Single flight: later calls join the build.

        full, full_total = filename_rename.list_filename_rename_candidates(limit=5, offset=0, allow_prefix=True)
        self.assertEqual(full_total, self.PHOTOS)
        self.assertEqual(full, page)

    def test_pages_without_allow_prefix_and_with_a_total_keep_using_the_full_list(self):
        storage.app_cache.clear()
        with patch.object(filename_rename, "_filename_rename_prefix_page") as prefix:
            page, total = filename_rename.list_filename_rename_candidates(limit=5, offset=0)
        prefix.assert_not_called()
        self.assertEqual((len(page), total), (5, self.PHOTOS))
