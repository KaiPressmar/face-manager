import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.import_sources import create_import_sources_router
from backend.db import schema
from backend.services import filename_rename, location_aliases, storage
from backend.services.pipeline import ImportProcessor


@unittest.skipIf(os.name == "nt", "Symlink aliases need POSIX symlinks")
class AliasLibraryCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.real = self.root / "run" / "media"
        self.real.mkdir(parents=True)
        (self.root / "var").mkdir()
        self.alias = self.root / "var" / "run"
        self.alias.symlink_to(self.root / "run", target_is_directory=True)
        database = patch.object(schema, "DB_PATH", str(self.root / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)

    def alias_of(self, path):
        return self.alias / Path(path).relative_to(self.root / "run")


class CanonicalPathTest(AliasLibraryCase):
    def test_alias_folder_resolves_to_the_real_folder_but_files_keep_their_name(self):
        photo = self.real / "a.jpg"
        photo.touch()
        self.assertEqual(location_aliases.canonical_location_path(str(self.alias_of(photo))), str(photo))
        link = self.real / "link.jpg"
        link.symlink_to(photo)
        self.assertEqual(location_aliases.canonical_location_path(str(link)), str(link))
        self.assertEqual(location_aliases.canonical_source_path(str(self.alias_of(self.real))), str(self.real))

    def test_scanned_alias_paths_are_rebased_below_the_real_folder(self):
        (self.real / "sub").mkdir()
        for name in ("a.jpg", "sub/b.jpg"):
            (self.real / name).touch()
        alias_folder = self.alias_of(self.real)
        scanned = ImportProcessor._find_images(alias_folder)
        self.assertTrue(all(str(path).startswith(str(self.alias)) for path in scanned))
        rebased = location_aliases.rebase_paths(alias_folder, scanned)
        self.assertEqual(rebased, [self.real / "a.jpg", self.real / "sub" / "b.jpg"])
        self.assertEqual(location_aliases.rebase_paths(self.real, rebased), rebased)


class AliasRenameTest(AliasLibraryCase):
    def _person(self, conn, name):
        person = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
        return conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid

    def _photo(self, conn, cluster, name, *, real=True, alias=True, copy=None, created="2026-01-01T00:00:00"):
        path = self.real / name
        path.touch()
        image_id = conn.execute(
            "INSERT INTO image(path,directory,filename) VALUES (?,?,?)",
            (str(path), str(path.parent), path.name),
        ).lastrowid
        conn.execute("INSERT INTO face(image_id,cluster_id) VALUES (?,?)", (image_id, cluster))
        locations = {}
        # The alias location is registered first, as the older import did.
        if alias:
            locations["alias"] = self.alias_of(path)
        if real:
            locations["real"] = path
        if copy:
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.touch()
            locations["copy"] = copy
        ids = {}
        for kind, location in locations.items():
            ids[kind] = conn.execute(
                "INSERT INTO image_location(image_id,path,directory,filename,created_at) VALUES (?,?,?,?,?)",
                (image_id, str(location), str(location.parent), location.name, created),
            ).lastrowid
        return image_id, ids

    def test_duplicate_alias_locations_are_ignored_and_the_real_one_is_listed(self):
        with closing(schema.get_conn()) as conn:
            cluster = self._person(conn, "Kai")
            image_id, ids = self._photo(conn, cluster, "both.jpg")
            only_alias_id, only_alias = self._photo(conn, cluster, "alias-only.jpg", real=False)
            copy = self.root / "elsewhere" / "both copy.jpg"
            copy_id, copy_ids = self._photo(conn, cluster, "twice.jpg", copy=copy)
            conn.commit()
            ignored = location_aliases.load_alias_location_ids(conn)

        self.assertEqual(ignored, {ids["alias"], copy_ids["alias"]})
        candidates, total = filename_rename.list_filename_rename_candidates(limit=None)
        paths = sorted(item["path"] for item in candidates)
        self.assertEqual(
            paths,
            sorted(
                [
                    str(self.real / "both.jpg"),
                    str(self.alias_of(self.real / "alias-only.jpg")),
                    str(self.real / "twice.jpg"),
                    str(copy),
                ]
            ),
        )
        self.assertEqual(total, 4)
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 4)
        self.assertEqual(len({item["image_id"] for item in candidates if item["image_id"] == image_id}), 1)

    def test_two_aliases_of_one_file_keep_the_lowest_location_id(self):
        second_alias = self.root / "var" / "second"
        second_alias.symlink_to(self.root / "run", target_is_directory=True)
        photo = self.real / "x.jpg"
        photo.touch()
        locations = [
            (7, 1, str(self.alias_of(photo))),
            (3, 1, str(second_alias / "media" / "x.jpg")),
        ]
        self.assertEqual(location_aliases.alias_location_ids(locations), {7})


class RenamePagingTest(AliasLibraryCase):
    PHOTOS = 60

    def setUp(self):
        super().setUp()
        with closing(schema.get_conn()) as conn:
            person = conn.execute("INSERT INTO person(name) VALUES ('Kai')").lastrowid
            cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
            for index in range(self.PHOTOS):
                path = self.real / f"photo-{index:03d}.jpg"
                path.touch()
                image_id = conn.execute(
                    "INSERT INTO image(path,directory,filename) VALUES (?,?,?)",
                    (str(path), str(path.parent), path.name),
                ).lastrowid
                conn.execute("INSERT INTO face(image_id,cluster_id) VALUES (?,?)", (image_id, cluster))
                conn.execute(
                    "INSERT INTO image_location(image_id,path,directory,filename,created_at) VALUES (?,?,?,?,?)",
                    (image_id, str(path), str(path.parent), path.name, f"2026-01-{index % 28 + 1:02d}T00:00:00"),
                )
            conn.commit()

    def _read_rows(self, **page):
        read = []
        original = filename_rename._fetch_filename_rename_candidate_rows

        def counting(*args, **kwargs):
            rows = original(*args, **kwargs)
            read.append(len(rows))
            return rows

        storage.app_cache.clear()
        # A small scan batch makes a scan that grows with the offset visible.
        with (
            patch.object(filename_rename, "_fetch_filename_rename_candidate_rows", counting),
            patch.object(filename_rename, "MAX_IMAGE_PAGE_SIZE", 10),
        ):
            items, total = filename_rename.list_filename_rename_candidates(**page)
        return sum(read), items, total

    def test_a_late_page_reads_no_more_rows_than_the_first_page(self):
        first_rows, first, first_total = self._read_rows(limit=5, offset=0)
        late_rows, late, late_total = self._read_rows(limit=5, offset=self.PHOTOS - 5)
        self.assertLessEqual(late_rows, first_rows)
        self.assertEqual((first_total, late_total), (self.PHOTOS, self.PHOTOS))
        self.assertEqual(len(first), 5)
        self.assertEqual(len(late), 5)

    def test_pages_share_one_scan_and_the_total_never_changes(self):
        storage.app_cache.clear()
        original = filename_rename._fetch_filename_rename_candidate_rows
        with patch.object(filename_rename, "_fetch_filename_rename_candidate_rows", wraps=original) as fetch:
            totals, seen = set(), []
            for offset in (0, 25, 50, 55, 0):
                items, total = filename_rename.list_filename_rename_candidates(limit=25, offset=offset)
                totals.add(total)
                seen.extend(item["path"] for item in items)
            totals.add(filename_rename.count_filename_rename_candidates())
        self.assertEqual(totals, {self.PHOTOS})
        self.assertEqual(fetch.call_count, 1)
        everything, _ = filename_rename.list_filename_rename_candidates(limit=None)
        self.assertEqual(len({item["path"] for item in everything}), self.PHOTOS)
        self.assertEqual(seen[:25], [item["path"] for item in everything[:25]])
        self.assertEqual(seen[50:55], [item["path"] for item in everything[50:55]])

    def test_changes_invalidate_the_cached_list(self):
        self.assertEqual(filename_rename.count_filename_rename_candidates(), self.PHOTOS)
        (self.real / "photo-000.jpg").unlink()
        storage.invalidate_image_query_cache()
        self.assertEqual(filename_rename.count_filename_rename_candidates(), self.PHOTOS - 1)


class _FakeSources:
    def __init__(self):
        self.registered, self.relinked = [], []

    def register(self, path):
        self.registered.append(path)
        return {"id": "source", "folder_path": path, "pending_path": None, "conflict_candidates": []}

    def relink(self, source_id, path, *, confirm):
        self.relinked.append((path, confirm))
        return {"id": source_id, "folder_path": path, "pending_path": path, "conflict_candidates": []}


class ImportSourceValidationTest(AliasLibraryCase):
    def setUp(self):
        super().setUp()
        self.sources = _FakeSources()
        app = FastAPI()
        app.include_router(create_import_sources_router(self.sources, lambda request: "linux"))
        self.client = TestClient(app)
        epoch = patch("backend.api.import_sources.get_library_epoch", return_value="library")
        epoch.start()
        self.addCleanup(epoch.stop)

    def test_missing_folder_is_rejected_with_a_german_message(self):
        response = self.client.post(
            "/api/import-sources",
            json={"library_id": "library", "folder_path": str(self.root / "missing")},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Der Ordner existiert nicht", response.json()["detail"])
        self.assertEqual(self.sources.registered, [])

    def test_a_file_is_not_a_folder(self):
        photo = self.root / "photo.jpg"
        photo.touch()
        response = self.client.post(
            "/api/import-sources",
            json={"library_id": "library", "folder_path": str(photo)},
        )
        self.assertEqual(response.status_code, 422)

    def test_alias_folder_is_registered_under_its_real_path(self):
        response = self.client.post(
            "/api/import-sources",
            json={"library_id": "library", "folder_path": str(self.alias_of(self.real))},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.sources.registered, [str(self.real)])

    def test_relink_target_is_resolved_too(self):
        response = self.client.post(
            "/api/import-sources/source/relink",
            json={"library_id": "library", "folder_path": str(self.alias_of(self.real))},
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.sources.relinked, [(str(self.real), False)])


if __name__ == "__main__":
    unittest.main()
