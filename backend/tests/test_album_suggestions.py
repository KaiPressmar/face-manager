import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.album_suggestions import create_album_suggestions_router
from backend.db import schema


class AlbumSuggestionsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        application = FastAPI()
        application.include_router(create_album_suggestions_router())
        self.client = TestClient(application)
        self.addCleanup(self.client.close)

    def photo(self, image_id, instant, longitude=None, *, source="exif_original_offset", wall=True):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                """INSERT INTO image (id, path, directory, filename, latitude, longitude, captured_at, captured_at_utc,
                                      capture_time_source)
                   VALUES (?, ?, 'camera', ?, ?, ?, ?, ?, ?)""",
                (
                    image_id,
                    f"{image_id}.jpg",
                    f"{image_id}.jpg",
                    0 if longitude is not None else None,
                    longitude,
                    instant.isoformat() if wall else None,
                    instant.replace(tzinfo=timezone.utc).isoformat() if source != "local" else None,
                    source,
                ),
            )

    def test_event_without_gps_groups_across_midnight_and_ignores_distant_days(self):
        start = datetime(2026, 1, 2, 23, 45)
        for image_id in range(1, 5):
            self.photo(image_id, start + timedelta(minutes=10 * image_id), source="local")
        self.photo(5, start + timedelta(days=2), source="local")
        listing = self.client.get("/api/album-suggestions").json()
        self.assertEqual(listing["years"], [2026])
        self.assertEqual(len(listing["suggestions"]), 1)
        suggestion = listing["suggestions"][0]
        self.assertEqual(
            (suggestion["kind"], suggestion["from_date"], suggestion["to_date"]), ("event", "2026-01-02", "2026-01-03")
        )
        self.photo(6, start, source="local")
        detail = self.client.get(f"/api/album-suggestions/{suggestion['id']}?year=2026").json()
        self.assertEqual(detail["image_ids"], [6, 1, 2, 3, 4])
        self.assertEqual(detail["optional_images"], [])
        self.assertEqual(detail["location_hints"], [])

    def test_trip_includes_inferred_same_stop_photo_and_flags_vacation_once(self):
        start = datetime(2026, 1, 2, 10)
        self.photo(10, start, 5)
        self.photo(11, start + timedelta(minutes=7))
        self.photo(12, start + timedelta(minutes=14), 5.0001)
        self.photo(13, start + timedelta(days=1, minutes=-10), 5.4)
        listing = self.client.get("/api/album-suggestions?year=2026").json()
        trips = [item for item in listing["suggestions"] if item["kind"] == "trip"]
        self.assertEqual(len(trips), 1)
        self.assertTrue(trips[0]["possible_vacation"])
        detail = self.client.get(f"/api/album-suggestions/{trips[0]['id']}?year=2026").json()
        self.assertEqual(detail["image_ids"], [10, 11, 12, 13])
        self.assertEqual(detail["inferred_ids"], [11])
        self.assertEqual(
            detail["location_hints"],
            [
                {"latitude": 0.0, "longitude": 5.0},
                {"latitude": 0.0, "longitude": 5.4},
            ],
        )
        self.assertRegex(detail["expected_library_id"], "^[0-9a-f]{32}$")
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                tuple(conn.execute("SELECT latitude, longitude FROM image WHERE id = 11").fetchone()), (None, None)
            )

    def test_intervening_utc_only_location_splits_a_trip_at_the_same_destination(self):
        start = datetime(2026, 1, 2, 10)
        self.photo(1, start, 5)
        self.photo(2, start + timedelta(hours=25), 5.0001)
        self.assertEqual(len(self.client.get("/api/album-suggestions").json()["suggestions"]), 1)

        self.photo(3, start + timedelta(hours=4), 8, wall=False, source="gps_utc")
        self.assertEqual(self.client.get("/api/album-suggestions").json()["suggestions"], [])

    def test_optional_visual_match_stays_opt_in_and_respects_intervening_location(self):
        start = datetime(2026, 1, 2, 10)
        self.photo(10, start, 5)
        self.photo(11, start + timedelta(minutes=10))
        self.photo(12, start + timedelta(hours=2), 5.11)
        self.photo(14, start + timedelta(hours=4), 5.7)

        class VisualSearch:
            enabled = True

            def similar(self, image_id, *, limit, eligible_ids):
                return {"items": [{"id": photo_id, "score": 0.99} for photo_id in eligible_ids]}

        app = FastAPI()
        app.include_router(create_album_suggestions_router(VisualSearch()))
        with TestClient(app) as client:
            (trip,) = client.get("/api/album-suggestions").json()["suggestions"]
            path = f"/api/album-suggestions/{trip['id']}?year=2026"
            detail = client.get(path).json()
            self.assertEqual(detail["image_ids"], [10, 12, 14])
            self.assertEqual([photo["id"] for photo in detail["optional_images"]], [11])
            self.photo(13, start + timedelta(minutes=15), 5.01, wall=False)
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["optional_images"], [])

    def test_optional_confirmed_people_are_corroboration_for_nearby_photos(self):
        start = datetime(2026, 1, 2, 10)
        self.photo(10, start, 5)
        self.photo(11, start + timedelta(minutes=10))
        self.photo(12, start + timedelta(hours=2), 5.7)
        self.photo(13, start + timedelta(days=2))
        with closing(schema.get_conn()) as conn, conn:
            for name in ("Maria", "Thomas"):
                person = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
                cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
                for photo_id in (10, 11, 12, 13):
                    face = conn.execute(
                        """INSERT INTO face(cluster_id, image_id, bbox_x, bbox_y, bbox_w, bbox_h)
                           VALUES (?, ?, 0, 0, 20, 20)""",
                        (cluster, photo_id),
                    ).lastrowid
                    conn.execute(
                        """INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id)
                           VALUES (?, 'accepted', ?)""",
                        (face, person),
                    )
        (trip,) = self.client.get("/api/album-suggestions").json()["suggestions"]
        detail = self.client.get(f"/api/album-suggestions/{trip['id']}?year=2026").json()
        self.assertEqual(
            detail["optional_images"], [{"id": 11, "reason": "Dieselben bestätigten Personen im selben Zeitraum"}]
        )

    def test_empty_and_invalid_year_are_handled(self):
        self.assertEqual(self.client.get("/api/album-suggestions").json()["year"], None)
        self.assertEqual(self.client.get("/api/album-suggestions?year=9999").status_code, 422)
        self.assertEqual(self.client.get("/api/album-suggestions/invalid?year=2026").status_code, 422)
