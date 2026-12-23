from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import ANY, patch

from fastapi import HTTPException
from types import SimpleNamespace

from backend import app
from backend.services.cache import app_cache
from backend.services import preview_cache_budget as budget, storage
from backend.tests.router_endpoints import image_rename_endpoints


class SettingsApiTest(unittest.TestCase):
    def setUp(self):
        app_cache.clear()

    def test_preview_limit_defaults_and_updates_without_stopping_clustering(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(budget, "get_data_root") as data_root,
            patch.object(budget, "Timer"),
            patch.object(app.auto_cluster_queue, "request_cancel") as cancel,
            patch.object(app.face_thumbnail_warmup_queue, "wake") as wake,
        ):
            data_root.return_value = Path(directory)
            current = app.api_get_settings()
            self.assertEqual(current["preview_cache_limit_mib"], 768)
            self.assertEqual(current["preview_cache_limit_mib_default"], 768)
            self.assertFalse(current["preview_cache_limit_error"])
            for limit in (128, 1048576, None):
                result = app.api_update_settings({"preview_cache_limit_mib": limit})
                self.assertEqual(result["preview_cache_limit_mib"], limit)
                self.assertEqual(result["preview_cache_limit_mib_default"], 768)
                self.assertFalse(result["preview_cache_limit_error"])
                self.assertEqual(app.api_get_settings()["preview_cache_limit_mib"], limit)
            cancel.assert_not_called()
            self.assertEqual(wake.call_count, 3)

    def test_invalid_preview_limit_leaves_stored_value_untouched(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(budget, "get_data_root", return_value=Path(directory)),
            patch.object(budget, "Timer"),
        ):
            app.api_update_settings({"preview_cache_limit_mib": 2048})
            for limit in (127, 1048577, True, False, 128.0, "128", {}):
                with self.subTest(limit=limit), self.assertRaises(HTTPException) as raised:
                    app.api_update_settings({"preview_cache_limit_mib": limit})
                self.assertEqual(raised.exception.status_code, 400)
            self.assertEqual(app.api_get_settings()["preview_cache_limit_mib"], 2048)

    def test_preview_limit_write_failure_is_reported_without_waking_warmup(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(budget, "get_data_root", return_value=Path(directory)),
            patch.object(budget, "_persist_limit", side_effect=OSError("disk full")),
            patch.object(app.face_thumbnail_warmup_queue, "wake") as wake,
        ):
            with self.assertRaises(HTTPException) as raised:
                app.api_update_settings({"preview_cache_limit_mib": None})
            self.assertEqual(raised.exception.status_code, 500)
            self.assertEqual(app.api_get_settings()["preview_cache_limit_mib"], 768)
            wake.assert_not_called()

    def test_cache_only_put_loads_settings_before_committing(self):
        with (
            patch.object(app, "api_get_settings", side_effect=RuntimeError("SQLite unavailable")),
            patch.object(app, "set_preview_cache_limit_mib") as save,
        ):
            with self.assertRaises(RuntimeError):
                app.api_update_settings({"preview_cache_limit_mib": 128})
            save.assert_not_called()

    def test_mixed_cache_and_library_settings_are_rejected_before_writes(self):
        with (
            patch.object(app, "set_preview_cache_limit_mib") as save,
            patch.object(app, "set_ui_theme") as set_theme,
        ):
            with self.assertRaises(HTTPException) as raised:
                app.api_update_settings({"preview_cache_limit_mib": 128, "ui_theme": "dark"})
            self.assertEqual(raised.exception.status_code, 400)
            save.assert_not_called()
            set_theme.assert_not_called()

    @patch("backend.app.get_error_log_path", return_value="/tmp/face-manager/logs/error.log")
    @patch("backend.app.get_file_log_level", return_value="WARNING")
    @patch("backend.app.get_filename_person_block_separator", return_value=" - ")
    @patch("backend.app.get_filename_person_joiner", return_value=", ")
    @patch("backend.app.get_cluster_distance_threshold", return_value=0.42)
    def test_get_settings_returns_threshold_and_database_path(
        self,
        get_threshold,
        get_joiner,
        get_block_separator,
        get_file_log_level,
        get_error_log_path,
    ):
        result = app.api_get_settings()

        get_threshold.assert_called_once_with()
        get_joiner.assert_called_once_with()
        get_block_separator.assert_called_once_with()
        get_file_log_level.assert_called_once_with()
        get_error_log_path.assert_called_once_with()
        self.assertEqual(result["cluster_distance_threshold"], 0.42)
        self.assertEqual(
            result["cluster_distance_threshold_default"],
            app.DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
        )
        self.assertEqual(result["filename_person_suffix_format"], "DATEI - Name 1, Name 2.jpg")
        self.assertEqual(
            result["filename_person_joiner"],
            ", ",
        )
        self.assertEqual(result["filename_person_block_separator"], " - ")
        self.assertEqual(result["file_log_level"], "WARNING")
        self.assertEqual(result["file_log_level_default"], app.DEFAULT_FILE_LOG_LEVEL)
        self.assertEqual(result["database_path"], app.DB_PATH)
        self.assertEqual(result["error_log_path"], "/tmp/face-manager/logs/error.log")

    @patch("backend.app.schedule_full_recluster")
    @patch("backend.app.set_cluster_distance_threshold", return_value=0.61)
    def test_update_settings_persists_threshold_without_scheduling_recluster(
        self,
        set_threshold,
        schedule_full_recluster,
    ):
        result = app.api_update_settings({"cluster_distance_threshold": 0.61})

        set_threshold.assert_called_once_with(0.61, conn=ANY)
        schedule_full_recluster.assert_not_called()
        self.assertEqual(result["cluster_distance_threshold"], 0.61)

    @patch("backend.app.schedule_full_recluster")
    @patch("backend.app.set_cluster_distance_threshold", return_value=0.50)
    def test_update_settings_skips_recluster_when_threshold_is_unchanged(
        self,
        set_threshold,
        schedule_full_recluster,
    ):
        with patch("backend.app.get_cluster_distance_threshold", return_value=0.5):
            result = app.api_update_settings({"cluster_distance_threshold": 0.5})

        set_threshold.assert_called_once_with(0.5, conn=ANY)
        schedule_full_recluster.assert_not_called()
        self.assertEqual(result["cluster_distance_threshold"], 0.5)

    @patch("backend.error_logging.set_runtime_file_log_level", return_value="DEBUG")
    @patch("backend.app.set_file_log_level", return_value="DEBUG")
    def test_update_settings_persists_file_log_level(
        self,
        set_file_log_level,
        set_runtime_file_log_level,
    ):
        result = app.api_update_settings({"file_log_level": "debug"})

        set_file_log_level.assert_called_once_with("debug", conn=ANY)
        set_runtime_file_log_level.assert_called_once_with("DEBUG")
        self.assertEqual(result["file_log_level"], "DEBUG")

    @patch("backend.app.set_automatic_update_checks", return_value=False)
    @patch("backend.app.get_automatic_update_checks", return_value=True)
    def test_update_settings_persists_automatic_update_opt_out(
        self, _get_automatic_update_checks, set_automatic_update_checks
    ):
        result = app.api_update_settings({"automatic_update_checks": False})

        set_automatic_update_checks.assert_called_once_with(False, conn=ANY)
        self.assertFalse(result["automatic_update_checks"])

    @patch("backend.app.set_filename_person_block_separator", return_value=" - ")
    @patch("backend.app.set_filename_person_joiner", return_value=" / ")
    @patch("backend.app.get_filename_person_block_separator", return_value=" ")
    @patch("backend.app.get_filename_person_joiner", return_value=", ")
    @patch("backend.app.get_cluster_distance_threshold", return_value=0.5)
    def test_update_settings_persists_filename_person_rules(
        self,
        get_threshold,
        get_joiner,
        get_block_separator,
        set_joiner,
        set_block_separator,
    ):
        result = app.api_update_settings(
            {
                "filename_person_block_separator": " - ",
                "filename_person_joiner": " / ",
            }
        )

        get_threshold.assert_called_once_with()
        get_joiner.assert_called_once_with()
        get_block_separator.assert_called_once_with()
        set_joiner.assert_called_once_with(" / ", conn=ANY)
        set_block_separator.assert_called_once_with(" - ", conn=ANY)
        self.assertEqual(result["filename_person_joiner"], " / ")
        self.assertEqual(result["filename_person_block_separator"], " - ")

    @patch("backend.app.get_ui_appearance", return_value=("dark", None))
    def test_get_settings_includes_ui_theme(self, get_ui_appearance):
        result = app.api_get_settings()

        get_ui_appearance.assert_called_once_with()
        self.assertEqual(result["ui_theme"], "dark")
        self.assertEqual(result["ui_theme_default"], app.DEFAULT_UI_THEME)

    @patch("backend.app.set_ui_theme", return_value="light")
    def test_update_settings_persists_ui_theme(self, set_ui_theme):
        result = app.api_update_settings({"ui_theme": "light"})

        set_ui_theme.assert_called_once_with("light", conn=ANY)
        self.assertEqual(result["ui_theme"], "light")
        self.assertEqual(result["ui_theme_default"], app.DEFAULT_UI_THEME)

    @patch("backend.app.set_ui_theme", side_effect=ValueError("Invalid UI theme"))
    def test_update_settings_rejects_invalid_ui_theme(self, set_ui_theme):
        with self.assertRaises(HTTPException) as raised:
            app.api_update_settings({"ui_theme": "rainbow"})

        self.assertEqual(raised.exception.status_code, 400)

    def test_appearance_accent_is_normalized_and_can_be_reset(self):
        library_id = app.api_get_settings()["library_id"]
        saved = app.api_update_settings(
            {"ui_theme": "dark", "ui_accent_color": "#00AAFF"}, expected_library_id=library_id
        )
        self.assertEqual((saved["ui_theme"], saved["ui_accent_color"]), ("dark", "#00aaff"))
        self.assertEqual(app.api_get_settings()["ui_accent_color"], "#00aaff")
        self.assertIsNone(
            app.api_update_settings({"ui_accent_color": None}, expected_library_id=library_id)["ui_accent_color"]
        )

    def test_appearance_rejects_invalid_accent_and_rolls_back_theme(self):
        initial = app.api_get_settings()
        for value in ("#eee", "#12345678", "red;", [], 42):
            with self.subTest(value=value), self.assertRaises(HTTPException) as raised:
                app.api_update_settings({"ui_theme": "dark", "ui_accent_color": value})
            self.assertEqual(raised.exception.status_code, 400)
        after = app.api_get_settings()
        self.assertEqual(
            (after["ui_theme"], after["ui_accent_color"]), (initial["ui_theme"], initial["ui_accent_color"])
        )

    def test_update_settings_rejects_invalid_threshold(self):
        with self.assertRaises(HTTPException) as raised:
            app.api_update_settings({"cluster_distance_threshold": 1.5})

        self.assertEqual(raised.exception.status_code, 400)

    def test_update_settings_requires_mutable_payload(self):
        with self.assertRaises(HTTPException) as raised:
            app.api_update_settings({})

        self.assertEqual(raised.exception.status_code, 400)

    @patch("backend.app.schedule_full_recluster")
    @patch("backend.app.auto_tune_cluster_distance_threshold")
    def test_auto_tune_threshold_does_not_schedule_recluster(
        self,
        auto_tune,
        schedule_full_recluster,
    ):
        auto_tune.return_value = {
            "threshold": 0.37,
            "sample_size": 12,
            "person_count": 3,
            "same_person_accuracy": 0.9,
            "different_person_accuracy": 0.95,
            "balanced_accuracy": 0.925,
        }

        result = app.api_auto_tune_cluster_threshold()

        self.assertEqual(result["threshold"], 0.37)
        schedule_full_recluster.assert_not_called()

    @patch(
        "backend.app.auto_tune_cluster_distance_threshold",
        side_effect=ValueError("Assign more people."),
    )
    def test_auto_tune_threshold_reports_insufficient_training_data(self, auto_tune):
        with self.assertRaises(HTTPException) as raised:
            app.api_auto_tune_cluster_threshold()

        self.assertEqual(raised.exception.status_code, 422)

    @patch("backend.api.image_renames.list_available_image_persons", return_value=["Kai"])
    @patch("backend.api.image_renames.count_filename_rename_candidates", return_value=1)
    @patch("backend.api.image_renames.list_filename_rename_candidates")
    @patch("backend.api.image_renames.normalize_import_folder_path", return_value="/photos")
    def test_get_image_rename_candidates_returns_payload(
        self,
        normalize_import_folder_path,
        list_filename_rename_candidates,
        count_filename_rename_candidates,
        list_available_image_persons,
    ):
        request = SimpleNamespace(headers={"x-face-manager-display-platform": "linux"})
        list_filename_rename_candidates.return_value = (
            [
                {
                    "location_id": 1,
                    "image_id": 2,
                    "path": "/photos/a.jpg",
                    "directory": "/photos",
                    "created_at": "2026-06-01T00:00:00+00:00",
                    "current_filename": "a.jpg",
                    "proposed_filename": "a Kai.jpg",
                    "proposed_path": "/photos/a Kai.jpg",
                    "detected_person_names": ["Kai"],
                    "current_suffix_person_names": [],
                }
            ],
            1,
        )

        result = image_rename_endpoints()["api_get_image_rename_candidates"](
            request,
            folders=["/photos"],
            persons=["Kai"],
            sort_by="date",
            sort_direction="desc",
            limit=100,
            offset=0,
        )

        normalize_import_folder_path.assert_called_once_with("/photos")
        list_filename_rename_candidates.assert_called_once_with(
            folders=["/photos"],
            persons=["Kai"],
            sort_by="date",
            sort_direction="desc",
            limit=100,
            offset=0,
            allow_prefix=False,
        )
        count_filename_rename_candidates.assert_called_once_with(
            folders=["/photos"],
            persons=["Kai"],
            sort_by="date",
            sort_direction="desc",
        )
        list_available_image_persons.assert_called_once_with(["/photos"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["path"], "/photos/a.jpg")

    @patch("backend.api.image_renames.list_available_image_persons", return_value=["Kai"])
    @patch("backend.api.image_renames.count_filename_rename_candidates")
    @patch("backend.api.image_renames.list_filename_rename_candidates")
    @patch("backend.api.image_renames.normalize_import_folder_path", return_value="/photos")
    def test_get_image_rename_candidates_can_skip_total_count(
        self,
        normalize_import_folder_path,
        list_filename_rename_candidates,
        count_filename_rename_candidates,
        list_available_image_persons,
    ):
        request = SimpleNamespace(headers={"x-face-manager-display-platform": "linux"})
        list_filename_rename_candidates.return_value = ([], 0)

        result = image_rename_endpoints()["api_get_image_rename_candidates"](
            request,
            folders=["/photos"],
            persons=[],
            sort_by="date",
            sort_direction="desc",
            limit=25,
            offset=0,
            include_total=False,
        )

        normalize_import_folder_path.assert_called_once_with("/photos")
        list_filename_rename_candidates.assert_called_once_with(
            folders=["/photos"],
            persons=[],
            sort_by="date",
            sort_direction="desc",
            limit=25,
            offset=0,
            allow_prefix=True,
        )
        count_filename_rename_candidates.assert_not_called()
        list_available_image_persons.assert_called_once_with(["/photos"])
        self.assertIsNone(result["total"])

    @patch("backend.app.import_queue")
    def test_export_database_requires_idle_queue(self, import_queue):
        import_queue.has_work.return_value = True

        with self.assertRaises(HTTPException) as raised:
            app.api_export_database()

        self.assertEqual(raised.exception.status_code, 409)

    @patch("backend.app.schedule_version_clustering_upgrade", return_value=True)
    @patch("backend.app.validate_database_file")
    @patch("backend.app.reset_import_resources")
    @patch("backend.app.init_db")
    @patch("backend.services.library_restore.commit_restore")
    @patch("backend.services.library_restore.arm_restore")
    @patch("backend.services.library_restore.replace_restore_database")
    @patch("backend.app.import_queue")
    @patch("backend.app.os.close")
    @patch("backend.app.tempfile.mkstemp")
    def test_import_database_replaces_file_and_refreshes_resources(
        self,
        mkstemp,
        _,
        import_queue,
        replace,
        arm,
        commit,
        init_db,
        reset_import_resources,
        validate_database_file,
        schedule_version_clustering_upgrade,
    ):
        import_queue.has_work.return_value = False
        import_queue.snapshot.return_value = {"running_count": 0, "queued_count": 0}
        mkstemp.return_value = (12, "/tmp/import.sqlite")

        with (
            patch.object(app.Path, "write_bytes") as write_bytes,
            patch.object(app.Path, "exists", return_value=False),
            patch.object(app.Path, "unlink"),
        ):
            result = app.api_import_database(b"sqlite")

        write_bytes.assert_called_once_with(b"sqlite")
        validate_database_file.assert_called_once()
        arm.assert_called_once_with(app.Path(app.DB_PATH), None, validate_database_file)
        replace.assert_called_once_with(app.Path(app.DB_PATH), app.Path("/tmp/import.sqlite"))
        commit.assert_called_once_with(app.Path(app.DB_PATH))
        init_db.assert_called_once_with(recover=False, scan_sources=False)
        schedule_version_clustering_upgrade.assert_called_once_with()
        reset_import_resources.assert_called_once_with()
        self.assertEqual(result, {"status": "imported"})


class SettingsAtomicityTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "settings.sqlite"
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection_patch = patch.object(storage, "get_conn", side_effect=self.connect)
        connection_patch.start()
        self.addCleanup(connection_patch.stop)

    def connect(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        return connection

    def values(self):
        with closing(sqlite3.connect(self.database)) as connection:
            return dict(connection.execute("SELECT key, value FROM app_settings"))

    def test_invalid_last_value_rolls_back_earlier_keys_and_side_effects(self):
        with (
            patch.object(storage, "invalidate_query_cache_tags") as invalidate,
            patch("backend.error_logging.set_runtime_file_log_level") as runtime_level,
            self.assertRaises(HTTPException) as raised,
        ):
            app.api_update_settings(
                {
                    "filename_person_joiner": "-",
                    "file_log_level": "debug",
                    "ui_theme": "dark",
                    "automatic_update_checks": "invalid",
                }
            )
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(self.values(), {})
        invalidate.assert_not_called()
        runtime_level.assert_not_called()

    def test_failed_sqlite_statement_keeps_prior_values_and_releases_writer(self):
        with closing(self.connect()) as connection, connection:
            connection.execute("INSERT INTO app_settings VALUES ('filename_person_joiner', 'original')")
            connection.execute("""
                CREATE TRIGGER reject_theme BEFORE INSERT ON app_settings
                WHEN NEW.key = 'ui_theme' BEGIN SELECT RAISE(ABORT, 'fixture rejects theme'); END
            """)
        with patch.object(storage, "invalidate_query_cache_tags") as invalidate:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture rejects theme"):
                app.api_update_settings({"filename_person_joiner": "-", "ui_theme": "dark"})
            invalidate.assert_not_called()
        self.assertEqual(self.values(), {"filename_person_joiner": "original"})
        self.assertEqual(storage.set_filename_person_joiner("standalone"), "standalone")
        self.assertEqual(self.values(), {"filename_person_joiner": "standalone"})

    def test_runtime_and_cache_observe_committed_settings(self):
        observed = []
        expected = {
            "filename_person_joiner": "-",
            "file_log_level": "DEBUG",
            "ui_theme": "dark",
            "automatic_update_checks": "0",
        }
        with (
            patch.object(
                storage, "invalidate_query_cache_tags", side_effect=lambda *tags: observed.append((tags, self.values()))
            ),
            patch(
                "backend.error_logging.set_runtime_file_log_level",
                side_effect=lambda level: observed.append((level, self.values())),
            ),
        ):
            result = app.api_update_settings(
                {
                    "filename_person_joiner": "-",
                    "file_log_level": "debug",
                    "ui_theme": "dark",
                    "automatic_update_checks": False,
                }
            )
        self.assertEqual(self.values(), expected)
        self.assertEqual(observed, [(("settings", "renames"), expected), ("DEBUG", expected)])
        self.assertEqual(result["ui_theme"], "dark")
        self.assertFalse(result["automatic_update_checks"])

    def test_profile_and_legacy_threshold_preserve_strictness_precedence(self):
        result = app.api_update_settings({"cluster_distance_threshold": 0.5, "clustering_strictness": 0.4})
        self.assertAlmostEqual(result["cluster_distance_threshold"], 0.6)
        self.assertAlmostEqual(float(self.values()["cluster_distance_threshold"]), 0.6)
