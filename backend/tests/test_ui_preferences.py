import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from fastapi import HTTPException, Response

from backend import app
from backend.services import ui_preferences


class UiPreferencesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        data_root = patch.object(ui_preferences, "get_data_root", return_value=self.root)
        data_root.start()
        self.addCleanup(data_root.stop)

    def read(self):
        response = Response()
        values = app.api_get_ui_preferences(response)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return values

    def update(self, values, **options):
        return app.api_update_ui_preferences({"values": values, **options})

    def test_sparse_merge_and_legacy_import(self):
        self.assertEqual(self.read(), {})
        self.assertEqual(
            self.update({"map_style": "satellite", "map_country_names": False}),
            {
                "map_style": "satellite",
                "map_country_names": False,
            },
        )
        imported = self.update(
            {
                "map_style": "landscape",
                "map_country_names": True,
                "image_grid_size": "large",
                "help_introduction_seen": True,
                "help_introduction_v2": "step_3",
            },
            only_if_absent=True,
        )
        self.assertEqual(
            imported,
            {
                "map_style": "satellite",
                "map_country_names": False,
                "image_grid_size": "large",
                "help_introduction_seen": True,
                "help_introduction_v2": "step_3",
            },
        )
        self.assertEqual(self.update({"map_style": "standard"}), {**imported, "map_style": "standard"})
        self.assertEqual(self.read(), {**imported, "map_style": "standard"})
        self.assertTrue((self.root / "ui-preferences.sqlite").is_file())

    def test_tour_steps_and_face_overlay_mode_are_accepted(self):
        for value in ("not_started", *(f"step_{number}" for number in range(1, 8)), "completed", "skipped"):
            with self.subTest(tour=value):
                self.assertEqual(self.update({"help_introduction_v2": value})["help_introduction_v2"], value)
        for value in ("all", "assigned", "none"):
            with self.subTest(overlay=value):
                self.assertEqual(self.update({"photo_face_overlay_mode": value})["photo_face_overlay_mode"], value)
        for bad_values in (
            {"help_introduction_v2": "step_0"},
            {"help_introduction_v2": "step_8"},
            {"photo_face_overlay_mode": "some"},
            {"photo_face_overlay_mode": True},
            {"photo_face_overlay_mode": None},
        ):
            with self.subTest(bad_values=bad_values), self.assertRaises(HTTPException) as raised:
                self.update(bad_values)
            self.assertEqual(raised.exception.status_code, 422)

    def test_offline_map_choice_survives_style_changes(self):
        self.update({"map_online_details": False})
        self.update({"map_style": "satellite"})
        self.assertIs(self.read()["map_online_details"], False)

    def test_photo_grouping_preferences_are_independent(self):
        self.update({"photo_folder_grouping": True})
        for mode in ("none", "year", "month", "day"):
            self.update({"photo_date_grouping": mode})
            self.assertEqual(self.read(), {"photo_date_grouping": mode, "photo_folder_grouping": True})

    def test_invalid_patch_does_not_write_valid_fields(self):
        for bad_values in (
            {"map_style": "street"},
            {"image_grid_size": "tiny"},
            {"photo_date_grouping": "folder"},
            {"photo_folder_grouping": "true"},
            {"map_country_names": "true"},
            {"map_country_names": 1},
            {"map_country_names": None},
            {"map_online_details": "true"},
            {"help_introduction_seen": []},
            {"help_introduction_v2": "step_999"},
            {"help_introduction_v2": True},
            {"ui_theme": "dark"},
        ):
            with self.subTest(bad_values=bad_values):
                with self.assertRaises(HTTPException) as raised:
                    self.update({"map_style": "standard", "help_introduction_seen": True, **bad_values})
                self.assertEqual(raised.exception.status_code, 422)
        for payload in (
            [],
            {},
            {"values": None},
            {"values": [["map_country_names", True]]},
            {"values": {"map_country_names": True}, "only_if_absent": "false"},
            {"values": {"map_country_names": True}, "unexpected": False},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException) as raised:
                    app.api_update_ui_preferences(payload)
                self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(self.read(), {})

    def test_parallel_disjoint_writes_and_legacy_import_preserve_the_latest_choice(self):
        start = Barrier(3)

        def update(values, **options):
            start.wait(timeout=5)
            return self.update(values, **options)

        with ThreadPoolExecutor(max_workers=3) as workers:
            futures = [
                workers.submit(update, {"map_style": "satellite"}),
                workers.submit(update, {"image_grid_size": "large"}),
                workers.submit(update, {"map_style": "landscape", "map_country_names": True}, only_if_absent=True),
            ]
            for future in futures:
                future.result(timeout=5)
        self.assertEqual(
            self.read(),
            {
                "map_style": "satellite",
                "map_country_names": True,
                "image_grid_size": "large",
            },
        )

    def test_saved_filters_round_trip_without_transient_selections(self):
        photo = {
            "id": "photo-test",
            "libraryId": "library-one",
            "name": "Funde",
            "filter": {
                "search": "Sommer",
                "persons": ["Anna"],
                "folders": ["/fotos"],
                "statuses": [],
                "fromDate": "2024-06-01",
                "toDate": "2024-08-31",
            },
        }
        review = {
            "id": "review-test",
            "libraryId": "library-two",
            "name": "Offene Gruppen",
            "filter": {"view": "open", "search": "Anna"},
        }

        def create(kind, entry):
            payload = {field: entry[field] for field in ("id", "name", "filter")}
            return app.api_change_saved_filter(kind, entry["libraryId"], {"action": "create", **payload})

        self.assertEqual(create("photos", photo), [photo])
        self.assertEqual(create("review", review), [review])
        self.assertEqual(app.api_list_saved_filters("photos", "library-one", Response()), [photo])
        self.assertEqual(app.api_list_saved_filters("photos", "library-two", Response()), [])
        with self.assertRaises(HTTPException) as raised:
            transient = {**photo, "filter": {**photo["filter"], "image_ids": [22]}}
            create("photos", transient)
        self.assertEqual(raised.exception.status_code, 422)
        with self.assertRaises(HTTPException) as raised:
            invalid_date = {**photo, "filter": {**photo["filter"], "fromDate": "2024-06-31"}}
            create("photos", invalid_date)
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(app.api_list_saved_filters("photos", "library-one", Response()), [photo])
        self.assertEqual(self.read(), {})

    def test_simultaneous_saved_filter_mutations_preserve_disjoint_edits_and_library_scope(self):
        start = Barrier(2)

        def create(filter_id):
            start.wait(timeout=5)
            return app.api_change_saved_filter(
                "photos",
                "library-one",
                {
                    "action": "create",
                    "id": filter_id,
                    "name": filter_id,
                    "filter": {"search": filter_id, "persons": [], "folders": [], "statuses": []},
                },
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(create, filter_id) for filter_id in ("first", "second")]
            for future in futures:
                future.result(timeout=5)
        app.api_change_saved_filter("photos", "library-two", {"action": "delete", "id": "first"})
        with self.assertRaises(HTTPException) as raised:
            app.api_change_saved_filter("photos", "library-two", {"action": "rename", "id": "second", "name": "wrong"})
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(
            {entry["name"] for entry in app.api_list_saved_filters("photos", "library-one", Response())},
            {"first", "second"},
        )
        self.assertEqual(app.api_list_saved_filters("photos", "library-two", Response()), [])

    def test_locked_database_reports_a_retryable_error(self):
        self.update({"map_style": "satellite"})
        with closing(sqlite3.connect(self.root / "ui-preferences.sqlite")) as locked, locked:
            locked.execute("BEGIN EXCLUSIVE")
            with self.assertLogs(app.logger, level="WARNING"), self.assertRaises(HTTPException) as raised:
                self.update({"map_style": "landscape"})
            self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(self.read(), {"map_style": "satellite"})
