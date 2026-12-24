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

    def test_short_day_outing_needs_return_and_sustained_evidence(self):
        start = datetime(2026, 3, 5, 9)
        for i, longitude in enumerate([0, 0.2, 0.2, 0.2, 0, 0, 0.2, 0, 0, 0.2, 0.2, 0.2]):
            day = 0 if i < 5 else 4 if i < 8 else 8
            self.photo(i + 1, start + timedelta(days=day, minutes=30 * i), longitude)
        result = self.client.post("/api/geo/visits", json={}).json()
        trips = [s for s in result["suggestions"] if s["kind"] == "trip"]
        self.assertEqual(
            [(s["from_date"], s["photo_count"], s["possible_vacation"]) for s in trips], [("2026-03-05", 5, False)]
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

    def test_visits_intersect_exact_members_before_limit_and_preserve_whole_event(self):
        start = datetime(2026, 3, 5, 9)
        for i in range(8):
            # Two distinct events at the same place on the same day.
            self.photo(
                i + 1, start + timedelta(hours=7 * (i // 4), minutes=i * 5), 179 if i != 1 else None, source="local"
            )
        self.photo(9, start + timedelta(days=1), -179)
        album_id = "a" * 32
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO album(id, name, created_at, updated_at) VALUES (?, 'Familie', '', '')", (album_id,)
            )
            conn.executemany(
                "INSERT INTO album_photo(album_id, image_id, position) VALUES (?, ?, ?)",
                [(album_id, i, i) for i in (1, 2, 3, 4, 5, 9)],
            )
            conn.executemany("INSERT INTO image_favorite VALUES (?, '')", [(i,) for i in (1, 2, 3, 5, 6, 9)])
        payload = {
            "bounds": {"west": 178, "east": -178, "south": -1, "north": 1},
            "from_date": "2026-03-05",
            "to_date": "2026-03-06",
            "album_id": album_id,
            "favorites_only": True,
            "image_ids": [1, 1, 2, 3, 4, 6, 9],
        }
        full = self.client.get("/api/album-suggestions?year=2026").json()["suggestions"]
        self.assertEqual([s["start_time"] for s in full], ["16:20", "09:00"])
        with patch("backend.services.album_suggestions.MAX_SUGGESTIONS", 1):
            visits = self.client.post("/api/geo/visits", json=payload).json()
            self.assertFalse(visits["truncated"])
            self.assertEqual(
                visits["suggestions"], [{**full[-1], "matching_count": 2, "matching_months": {"2026-03": 2}}]
            )
            self.assertEqual(
                visits["days"],
                [
                    {"date": "2026-03-06", "photo_count": 1, "cover_image_id": 9},
                    {"date": "2026-03-05", "photo_count": 2, "cover_image_id": 3},
                ],
            )
            self.assertTrue(self.client.post("/api/geo/visits", json={}).json()["truncated"])

    def test_visits_family_archive_keeps_all_days_independent_of_capture_limit(self):
        def family_photos():
            for year in range(2015, 2027):
                for day in range(180):
                    for frame in range(8):
                        path = f"{year}-{day}-{frame}.jpg"
                        instant = datetime(year, 1, 1, 9) + timedelta(days=day * 2, minutes=frame * 4)
                        yield path, path, instant.isoformat(), 10 + day % 4

        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                """INSERT INTO image(path,directory,filename,captured_at,latitude,longitude,capture_time_source)
                   VALUES (?, 'Familie', ?, ?, 48, ?, 'local')""",
                family_photos(),
            )
        latest = self.client.post("/api/geo/visits", json={}).json()
        self.assertEqual(latest["years"], list(range(2026, 2014, -1)))
        self.assertEqual(latest["year"], 2026)
        self.assertEqual(len(latest["days"]), 180)
        self.assertEqual(len(latest["suggestions"]), 180)
        self.assertTrue(all(s["matching_count"] == 8 for s in latest["suggestions"]))
        with patch("backend.services.album_suggestions.MAX_CAPTURE_ROWS", 100):
            previous = self.client.post("/api/geo/visits", json={"year": 2020}).json()
        self.assertTrue(previous["truncated"])
        self.assertEqual(len(previous["days"]), 180)
        self.assertEqual(previous["days"][-1]["date"], "2020-01-01")

    def test_visits_validate_selection_and_handle_missing_matches(self):
        self.photo(1, datetime(2026, 3, 4), 5)
        self.photo(2, datetime(2027, 3, 4))
        empty = {"years": [], "year": None, "days": [], "suggestions": [], "truncated": False}
        self.assertEqual(self.client.post("/api/geo/visits", json={"image_ids": []}).json(), empty)
        self.assertEqual(
            self.client.post("/api/geo/visits", json={"year": 2027}).json(), {**empty, "year": 2027, "years": [2026]}
        )
        for invalid in [
            {"year": 9999},
            {"year": False},
            {"unknown": 1},
            {"from_date": "2026-03-01", "to_date": "2025-03-01"},
        ]:
            self.assertEqual(self.client.post("/api/geo/visits", json=invalid).status_code, 422)
