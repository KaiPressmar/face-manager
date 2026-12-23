import hashlib
import sqlite3
import tempfile
import threading
import time
import unittest
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw

from backend.db import schema
from backend.models.semantic_model import SemanticModelBusy
from backend.services import visual_search as visual_search_module
from backend.services.geo_query import GeoPhotoSelection
from backend.services.photo_identity import file_identity, open_registered_photo
from backend.services.photo_index_changes import read_state
from backend.services.photo_work import PhotoWork
from backend.services.visual_search import (
    PhotoSearchScope,
    RegisteredPhotoPixels,
    VisualSearchError,
    VisualSearchService,
    _photo_fingerprint,
    _photo_variant_scores,
)


class ColourEncoder:
    """Synthetic colour vectors make ranking deterministic without model weights."""

    version = "test-colour-v1"

    def encode(self, image):
        result = np.zeros(1280, dtype=np.float32)
        result[:3] = np.asarray(image).mean(axis=(0, 1))
        return result


class VisualSearchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_root = self.root / "visual"
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.generation = 1

    def service(self, loader=ColourEncoder, idle=lambda: True, **options):
        service = VisualSearchService(
            self.data_root,
            is_idle=idle,
            generation=lambda: self.generation,
            model_loader=loader,
            encoder_version=ColourEncoder.version,
            **options,
        )
        self.addCleanup(service.stop)
        return service

    def photo(self, name, colour):
        path = self.root / (name + ".png")
        with Image.new("RGB", (22, 16), colour) as image:
            image.save(path)
        return self.register_photo(path)

    def register_photo(self, path):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with closing(schema.get_conn()) as conn, conn:
            image_id = conn.execute(
                "INSERT INTO image(path, directory, filename, content_hash, processed_at) VALUES (?, ?, ?, ?, 'now')",
                (str(path), str(self.root), path.name, digest),
            ).lastrowid
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (image_id, str(path), str(self.root), path.name),
            )
        return image_id, path

    def wait(self, service, predicate):
        deadline = time.monotonic() + 5
        while not predicate(service.status()) and time.monotonic() < deadline:
            time.sleep(0.025)
        self.assertTrue(predicate(service.status()), service.status())

    @staticmethod
    def ids(result):
        return [item["id"] for item in result["items"]]

    def test_disabled_does_not_create_index_or_prepare_model(self):
        loader = Mock(side_effect=AssertionError("Model should not be loaded"))
        service = self.service(loader)
        with patch(
            "backend.services.visual_search.sqlite3.connect", side_effect=AssertionError("Unexpected database access")
        ):
            service.wake()
            self.assertFalse(service.enabled)
            self.assertEqual(service.status()["state"], "disabled")
            with self.assertRaises(VisualSearchError) as error:
                service.similar(1)
            self.assertEqual(error.exception.status_code, 409)
        self.assertFalse(self.data_root.exists())
        loader.assert_not_called()

    def test_cold_model_memory_denial_does_not_mark_photos_unavailable(self):
        self.photo("photo", (255, 0, 0))
        attempted = threading.Event()
        memory_available = threading.Event()

        class ColdEncoder(ColourEncoder):
            def prepare_image(self):
                attempted.set()
                if not memory_available.is_set():
                    raise SemanticModelBusy("Zu wenig Arbeitsspeicher.")

            def encode_text(self, _):
                raise SemanticModelBusy("Zu wenig Arbeitsspeicher.")

        service = self.service(ColdEncoder, fingerprints=False)
        service.set_enabled(True)
        self.assertTrue(attempted.wait(2))
        self.assertEqual(service.status()["unavailable"], 0)
        with self.assertRaisesRegex(VisualSearchError, "Arbeitsspeicher") as denied:
            service.search_text("rotes Foto")
        self.assertEqual(denied.exception.status_code, 503)
        memory_available.set()
        self.wait(service, lambda status: status["indexed"] == 1)

    def test_cold_model_can_start_when_only_its_own_memory_reservation_fits(self):
        self.photo("photo", (255, 0, 0))
        work = PhotoWork(memory_headroom=lambda: 800)

        class ColdEncoder(ColourEncoder):
            def prepare_image(self):
                with work.reserve_model_memory("semantic-image-model", 512) as admitted:
                    if not admitted:
                        raise SemanticModelBusy("Zu wenig Arbeitsspeicher.")

        service = self.service(
            ColdEncoder,
            idle=work.may_start,
            fingerprints=False,
            parallelism=work.parallelism,
            work_slot=lambda: work.background_slot(work.may_start, "semantic-index"),
            preparation_slot=lambda: work.index_preparation_slot(work.may_start, "semantic-index"),
        )
        service.set_enabled(True)
        self.wait(service, lambda status: status["indexed"] == 1)

    def test_ranking_only_uses_verified_photos_and_survives_paused_restart(self):
        source, _ = self.photo("source", (255, 0, 0))
        near, _ = self.photo("near", (245, 10, 0))
        far, _ = self.photo("far", (0, 0, 255))
        changed, path = self.photo("changed", (10, 200, 8))
        with Image.new("RGB", (22, 16), (255, 30, 0)) as replacement:
            replacement.save(path)
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "partial" and status["indexed"] == 3)
        self.assertEqual(service.status()["unavailable"], 1)
        self.assertEqual(self.ids(service.similar(source)), [near, far])
        self.assertEqual(self.ids(service.similar(source, eligible_ids=[far, changed])), [far])
        with Image.new("RGB", (45, 37), (248, 8, 0)) as example:
            self.assertEqual(self.ids(service.search_image(example, limit=2)), [near, source])

        service.set_paused(True)
        service.stop()
        unavailable_loader = Mock(side_effect=AssertionError("Stored search does not need the encoder"))
        restarted = self.service(unavailable_loader)
        self.assertEqual(restarted.status()["state"], "paused")
        self.assertEqual(restarted.status()["indexed"], 3)
        self.assertEqual(self.ids(restarted.similar(source)), [near, far])
        unavailable_loader.assert_not_called()

        # Restore may reuse an ID with different content. Stored similarities
        # only match present IDs with the same fingerprint.
        self.generation += 1
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET content_hash = 'new-content' WHERE id = ?", (near,))
        self.assertEqual(restarted.status()["indexed"], 2)
        self.assertEqual(self.ids(restarted.similar(source)), [far])
        self.assertEqual(restarted.clear_index()["indexed"], 0)
        self.assertFalse((self.data_root / "visual-search.sqlite").exists())

    def test_scan_repairs_invalid_vector_length_and_values_without_reencoding_good_rows(self):
        first, _ = self.photo("length", (255, 0, 0))
        second, _ = self.photo("values", (0, 255, 0))
        good, _ = self.photo("good", (0, 0, 255))
        encoder = ColourEncoder()
        encoder.encode = Mock(wraps=encoder.encode)
        service = self.service(lambda: encoder, vector_dimensions=1280)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == 3)
        service.stop()
        encoder.encode.reset_mock()
        with closing(sqlite3.connect(service._index_path)) as conn, conn:
            good_vector = conn.execute("SELECT vector FROM photo_vector WHERE image_id = ?", (good,)).fetchone()[0]
            conn.execute("UPDATE photo_vector SET vector = ? WHERE image_id = ?", (b"xx", first))
            conn.execute(
                "UPDATE photo_vector SET vector = ? WHERE image_id = ?", (np.zeros(1280, dtype="<f2").tobytes(), second)
            )
        with self.assertRaises(VisualSearchError):
            service.similar(second)
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == 3)
        self.assertEqual(encoder.encode.call_count, 2)
        with closing(sqlite3.connect(service._index_path)) as conn:
            self.assertEqual(
                conn.execute("SELECT vector FROM photo_vector WHERE image_id = ?", (good,)).fetchone()[0], good_vector
            )

    def test_clean_reconciliation_does_not_open_writer_and_still_detects_same_id_replacement(self):
        first, _ = self.photo("old", (255, 0, 0))
        good, _ = self.photo("unchanged", (0, 255, 0))
        service = self.service(vector_dimensions=1280)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == 2)
        self.assertTrue(service.stop())
        service._stop.clear()
        service._signal.clear()
        request = service._request_state()

        with (
            patch.object(service, "_connect_index", side_effect=AssertionError("Clean scan opened a writer")),
            patch.object(service, "_valid_vector_values", side_effect=AssertionError("Clean scan audited values")),
        ):
            self.assertEqual(service._reconcile_index(request, ColourEncoder.version, audit=False), (2, 0))
        with patch.object(service, "_registered_features", side_effect=AssertionError("Empty fingerprint was retried")):
            service._backfill_fingerprints(request, ColourEncoder.version, good)

        # A library edit can replace the content without changing the count,
        # highest image ID, or generation. It must still be found on a normal scan.
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET content_hash = 'new-content' WHERE id = ?", (first,))
        self.assertEqual(service._reconcile_index(request, ColourEncoder.version, audit=False), (1, 0))
        self.assertEqual([row[0] for row in service._pending(request, ColourEncoder.version, 0, good)], [first])
        with closing(sqlite3.connect(service._index_path)) as conn:
            self.assertEqual(conn.execute("SELECT image_id FROM photo_vector").fetchall(), [(good,)])
            self.assertEqual(conn.execute("SELECT image_id FROM photo_fingerprint").fetchall(), [(good,)])

    def test_corrupt_derived_database_is_quarantined_and_rebuilt_only_when_enabled(self):
        photo, _ = self.photo("registered", (255, 0, 0))
        service = self.service(vector_dimensions=1280)
        self.data_root.mkdir()
        invalid = b"not a SQLite database" * 50
        service._index_path.write_bytes(invalid)
        unrelated = self.data_root / "other.sqlite"
        unrelated.write_bytes(invalid)
        service.wake()
        self.assertEqual(service._index_path.read_bytes(), invalid)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == 1)
        (backup,) = self.data_root.glob("visual-search-damaged-*/visual-search.sqlite")
        self.assertEqual(backup.read_bytes(), invalid)
        self.assertEqual(unrelated.read_bytes(), invalid)
        self.assertEqual(service.similar(photo)["items"], [])
        self.assertFalse(service.status()["paused"])

    def test_corrupt_derived_database_does_not_resume_a_paused_index(self):
        self.photo("registered", (255, 0, 0))
        service = self.service(vector_dimensions=1280)
        service.set_enabled(True)
        self.wait(service, lambda status: status["indexed"] == 1)
        service.set_paused(True)
        service.stop()
        service._index_path.write_bytes(b"not a SQLite database" * 50)
        restarted = self.service(vector_dimensions=1280)
        self.assertEqual(restarted.status()["state"], "paused")
        self.assertEqual(restarted.status()["indexed"], 0)
        self.assertFalse(restarted._index_path.exists())

    def test_returned_scope_retries_only_the_given_photo_and_preserves_good_vectors(self):
        recovered, path = self.photo("returning", (255, 0, 0))
        unrelated, other = self.photo("still_missing", (0, 255, 0))
        good, _ = self.photo("registered", (0, 0, 255))
        original = path.read_bytes()
        path.unlink()
        observer = Mock()
        service = self.service(on_unavailable=observer, vector_dimensions=1280)
        other.unlink()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "partial" and status["indexed"] == 1)
        self.assertIn(str(path), {call.args[0] for call in observer.call_args_list})
        with closing(sqlite3.connect(service._index_path)) as conn:
            old_vector = conn.execute("SELECT vector FROM photo_vector WHERE image_id = ?", (good,)).fetchone()[0]
            unrelated_retry = conn.execute(
                "SELECT retry_after FROM photo_vector WHERE image_id = ?", (unrelated,)
            ).fetchone()[0]
        path.write_bytes(original)
        service.retry_unavailable(self.generation, [recovered, good])
        self.wait(service, lambda status: status["state"] == "partial" and status["indexed"] == 2)
        with closing(sqlite3.connect(service._index_path)) as conn:
            self.assertEqual(
                conn.execute("SELECT vector FROM photo_vector WHERE image_id = ?", (good,)).fetchone()[0], old_vector
            )
            self.assertEqual(
                conn.execute("SELECT retry_after FROM photo_vector WHERE image_id = ?", (unrelated,)).fetchone()[0],
                unrelated_retry,
            )

    def indexed_service(self, *colours):
        ids = [self.photo(f"p{index}", colour)[0] for index, colour in enumerate(colours)]
        service = self.service(fingerprints=False)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready")
        return service, ids

    def test_truncated_flag_and_candidate_count_follow_the_limit(self):
        service, (source, a, b, c) = self.indexed_service((255, 0, 0), (240, 0, 0), (200, 0, 0), (120, 0, 0))
        exact = service.similar(source, limit=3)
        self.assertEqual((len(exact["items"]), exact["truncated"], exact["candidates"]), (3, False, 3))
        more = service.similar(source, limit=2)
        self.assertEqual((self.ids(more), more["truncated"], more["candidates"]), ([a, b], True, 3))
        with Image.new("RGB", (22, 16), (255, 0, 0)) as example:
            image = service.search_image(example, limit=2)
        self.assertEqual((len(image["items"]), image["truncated"], image["candidates"]), (2, True, 4))
        self.assertIs(type(image["truncated"]), bool)

    def test_limit_is_clamped_to_the_result_depth(self):
        service, (source, *rest) = self.indexed_service((255, 0, 0), (240, 0, 0), (200, 0, 0), (120, 0, 0), (60, 0, 0))
        with patch.object(visual_search_module, "RESULT_DEPTH", 3):
            clamped = service.similar(source, limit=50)
            self.assertEqual((self.ids(clamped), clamped["truncated"], clamped["candidates"]), (rest[:3], True, 4))
            fits = service.similar(source, limit=50, eligible_ids=rest[:3])
            self.assertEqual((len(fits["items"]), fits["truncated"], fits["candidates"]), (3, False, 3))

    def test_source_exclusion_and_scope_do_not_count_as_candidates(self):
        service, (source, a, b) = self.indexed_service((255, 0, 0), (240, 0, 0), (200, 0, 0))
        result = service.similar(source, limit=2, eligible_ids=[source, a, b])
        self.assertEqual((len(result["items"]), result["truncated"], result["candidates"]), (2, False, 2))
        empty = service.similar(source, eligible_ids=[])
        self.assertEqual((empty["items"], empty["truncated"], empty["candidates"]), ([], False, 0))

    def test_missing_index_reports_no_candidates(self):
        service = self.service(fingerprints=False)
        service.set_enabled(True)
        service._index_path.unlink(missing_ok=True)
        with Image.new("RGB", (22, 16), (255, 0, 0)) as example:
            result = service.search_image(example)
        self.assertEqual((result["items"], result["truncated"], result["candidates"]), ([], False, 0))

    def test_scoped_ranking_preserves_ties_and_excludes_the_source(self):
        source, _ = self.photo("source", (255, 0, 0))
        first, _ = self.photo("first", (240, 0, 0))
        second, _ = self.photo("second", (120, 0, 0))
        excluded, _ = self.photo("excluded", (253, 4, 0))
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready")

        unscoped = service.similar(source)["items"]
        self.assertEqual([item["id"] for item in unscoped], [first, second, excluded])
        eligible = [second, first, second, source, 9999]
        self.assertEqual(service.similar(source, eligible_ids=eligible)["items"], unscoped[:2])
        self.assertEqual(service.similar(source, eligible_ids=eligible, limit=1)["items"], unscoped[:1])
        self.assertEqual(service.similar(source, eligible_ids=[])["items"], [])
        self.assertEqual(service.similar(source, eligible_ids=[source, 9999])["items"], [])
        with Image.new("RGB", (22, 16), (247, 0, 0)) as example:
            self.assertEqual(self.ids(service.search_image(example, eligible_ids=eligible)), [source, first, second])

    def test_album_person_and_date_filter_share_exact_rank_and_coverage(self):
        source, _ = self.photo("source", (255, 0, 0))
        included, _ = self.photo("include", (250, 10, 0))
        old, _ = self.photo("old", (200, 30, 0))
        archived, _ = self.photo("archived", (240, 20, 0))
        album_id = "a" * 32
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO album(id, name, created_at, updated_at) VALUES (?, 'Album', 'now', 'now')", (album_id,)
            )
            conn.executemany(
                "INSERT INTO album_photo VALUES (?, ?, ?)",
                ((album_id, image_id, i) for i, image_id in enumerate((included, old, archived))),
            )
            person = conn.execute("INSERT INTO person(name) VALUES ('Test')").lastrowid
            cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
            for image_id, captured, state in (
                (included, "2024-01-02", "active"),
                (old, "2023-01-02", "active"),
                (archived, "2024-01-02", "archived"),
            ):
                conn.execute("UPDATE image SET captured_at = ? WHERE id = ?", (captured, image_id))
                conn.execute(
                    """
                    INSERT INTO face(image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h, embedding, review_status)
                    VALUES (?, ?, 0, 0, 1, 1, ?, ?)
                """,
                    (image_id, cluster, b"", state),
                )
            other_person = conn.execute("INSERT INTO person(name) VALUES ('Jill')").lastrowid
            other_cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (other_person,)).lastrowid
            conn.execute("INSERT INTO face(image_id, cluster_id) VALUES (?, ?)", (included, other_cluster))
        selection = GeoPhotoSelection(album_id=album_id, from_date=date(2024, 1, 1))
        scope = PhotoSearchScope(selection, person)
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready")
        self.assertEqual(self.ids(service.similar(source, eligible_ids=scope)), [included])
        named = PhotoSearchScope(selection, person_names=("TEST", "Jill"))
        self.assertEqual(self.ids(service.similar(source, eligible_ids=named)), [included])
        without_date = PhotoSearchScope(GeoPhotoSelection(album_id=album_id), person_names=("TEST", "Jill"))
        self.assertEqual(self.ids(service.similar(source, eligible_ids=without_date, limit=1)), [included])
        self.assertEqual(
            self.ids(service.similar(source, eligible_ids=PhotoSearchScope(GeoPhotoSelection(), person))),
            self.ids(service.similar(source, eligible_ids=[included, old])),
        )
        with service._read_index(service._request_state()) as conn:
            self.assertEqual(service._coverage(conn, ColourEncoder.version, scope), {"indexed": 1, "total": 1})

    def test_incremental_changes_index_and_remove_without_full_scan(self):
        removed, _ = self.photo("older", (255, 0, 0))
        service = self.service()
        service.set_enabled(True)
        self.wait(
            service,
            lambda status: status["state"] == "ready" and status["indexed"] == 1 and not service.background_pending(),
        )
        with patch.object(service, "_start_scan", wraps=service._start_scan) as full_scan:
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("DELETE FROM image_location WHERE image_id = ?", (removed,))
            added, _ = self.photo("newer", (0, 0, 255))
            with closing(schema.get_conn()) as conn:
                _, _, newest = read_state(conn)
            service.wake()

            def checkpoint_caught_up(_status):
                with closing(sqlite3.connect(service._index_path)) as conn:
                    saved = conn.execute("SELECT seq FROM photo_index_checkpoint").fetchone()
                return saved == (newest,) and not service.background_pending()

            self.wait(service, checkpoint_caught_up)
            with closing(sqlite3.connect(service._index_path)) as conn:
                self.assertEqual(conn.execute("SELECT image_id FROM photo_vector").fetchall(), [(added,)])
            full_scan.assert_not_called()
        self.assertEqual(service.status()["total"], 1)

    def test_journal_hole_falls_back_to_reconciliation(self):
        self.photo("first", (255, 0, 0))
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["indexed"] == 1 and status["state"] == "ready")
        with closing(schema.get_conn()) as conn:
            _, _, past = read_state(conn)
        self.photo("second", (200, 0, 0))
        self.photo("third", (150, 0, 0))
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DELETE FROM photo_index_change WHERE seq = ?", (past + 2,))
        with patch.object(service, "_start_scan", wraps=service._start_scan) as full_scan:
            service.wake()
            self.wait(service, lambda status: status["indexed"] == 3 and status["state"] == "ready")
            self.assertEqual(full_scan.call_count, 1)

    def test_reference_is_prepared_first_even_before_index_exists(self):
        first, _ = self.photo("early", (255, 0, 0))
        reference, _ = self.photo("late", (0, 0, 255))
        order = []

        class OrderedEncoder(ColourEncoder):
            def encode(inner, image):
                colour = image.getpixel((0, 0))
                order.append(reference if colour[2] else first)
                return super().encode(image)

        service = self.service(OrderedEncoder)
        with patch.object(service, "wake"):
            service.set_enabled(True)
            with self.assertRaises(VisualSearchError) as error:
                service.similar(reference)
            self.assertTrue(error.exception.reference_pending)
            self.assertFalse(service._index_path.exists())
        service.wake()
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == 2)
        self.assertEqual(order, [reference, first])

    def test_batch_rollback_leaves_vectors_and_progress_unchanged(self):
        photo, _ = self.photo("atomic", (255, 0, 0))
        service = self.service()
        with patch.object(service, "wake"):
            service.set_enabled(True)
        request = service._request_state()
        service._initialize_cycle(request)
        with service.library_read(*request) as conn:
            digest = conn.execute("SELECT content_hash FROM image WHERE id = ?", (photo,)).fetchone()[0]
        with patch.object(service, "_write_fingerprint", side_effect=sqlite3.OperationalError("test write failure")):
            with self.assertRaises(sqlite3.OperationalError):
                service._save_vectors(
                    ((photo, digest, False, (b"vector", b"fingerprint")),), ColourEncoder.version, request
                )
        with closing(sqlite3.connect(service._index_path)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM photo_vector").fetchone()[0], 0)
        self.assertIsNone(service.status()["last_commit_at"])

    def test_shared_decode_reuses_bytes_and_detects_replaced_source(self):
        _, path = self.photo("shared", (12, 34, 56))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        identity = file_identity(path.stat())
        pixels = RegisteredPhotoPixels()
        with patch("backend.services.visual_search.open_registered_photo", wraps=open_registered_photo) as open_photo:
            with pixels.open(1, str(path), digest, identity) as first:
                with pixels.open(1, str(path), digest, identity) as second:
                    self.assertEqual(first.tobytes(), second.tobytes())
            self.assertEqual(open_photo.call_count, 1)
            with Image.new("RGB", (22, 16), (0, 0, 0)) as new:
                new.save(path)
            with self.assertRaises(OSError), pixels.open(1, str(path), digest, identity):
                self.fail("An old shared decode was reused for replaced bytes")

    def test_compressed_photo_variant_recovers_the_original_at_a_low_cosine_score(self):
        original_path = self.root / "original.png"
        copy_path = self.root / "compressed.jpg"
        with Image.new("RGB", (250, 250), (25, 50, 90)) as photo:
            draw = ImageDraw.Draw(photo)
            draw.ellipse((18, 35, 213, 230), fill=(231, 155, 91))
            draw.polygon(((22, 35), (202, 25), (211, 105)), fill=(60, 127, 40))
            draw.rectangle((50, 114, 100, 146), fill=(28, 29, 42))
            photo.save(original_path)
            with photo.resize((90, 90), Image.Resampling.BOX) as scaled:
                scaled.save(copy_path, quality=17)
        original, _ = self.register_photo(original_path)
        compressed, _ = self.register_photo(copy_path)
        distractor, _ = self.photo("unrelated", (231, 155, 91))

        class ResolutionEncoder(ColourEncoder):
            def encode(self, image):
                return np.array([1, 0] if image.width > 100 else [0, 1])

        service = self.service(ResolutionEncoder)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready")
        first, second = service.similar(compressed)["items"]
        self.assertEqual(first, {"id": original, "score": 0.0, "is_variant": True})
        self.assertEqual(second, {"id": distractor, "score": 1.0})
        limited = service.similar(compressed, limit=1)
        self.assertEqual((limited["items"], limited["truncated"], limited["candidates"]), ([first], True, 2))
        self.assertEqual(service.similar(compressed, eligible_ids=[distractor])["items"], [second])
        with Image.open(copy_path) as example:
            self.assertEqual(
                service.search_image(example, eligible_ids=[original, distractor])["items"], [first, second]
            )

    def test_legacy_paused_index_remains_searchable_and_backfills_without_model_inference(self):
        source, _ = self.photo("one", (230, 15, 0))
        second, _ = self.photo("two", (210, 35, 0))
        initial = self.service()
        initial.set_enabled(True)
        self.wait(initial, lambda status: status["state"] == "ready")
        previous = initial.similar(source)
        initial.set_paused(True)
        initial.stop()
        index_path = self.data_root / "visual-search.sqlite"
        with closing(sqlite3.connect(index_path)) as conn, conn:
            conn.execute("DROP TABLE photo_fingerprint")

        loader = Mock(side_effect=AssertionError("Existing vectors should not need inference"))
        service = self.service(loader)
        self.assertEqual(service.status()["state"], "paused")
        self.assertEqual(service.similar(source)["items"], previous["items"])
        self.assertEqual(self.ids(service.similar(source)), [second])
        with closing(sqlite3.connect(index_path)) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='photo_fingerprint'").fetchone())
        service.set_paused(False)

        def all_fingerprints_saved(status):
            with closing(sqlite3.connect(index_path)) as conn:
                return (
                    status["state"] == "ready"
                    and conn.execute("SELECT count(*) FROM photo_fingerprint").fetchone()[0] == 2
                )

        self.wait(service, all_fingerprints_saved)
        self.assertEqual(service.status()["indexed"], 2)
        loader.assert_not_called()

    def test_local_colour_change_is_not_hidden_by_the_full_photo_average(self):
        with Image.new("RGB", (48, 48), (35, 40, 45)) as photo:
            ImageDraw.Draw(photo).rectangle((15, 15, 47, 47), fill=(200, 190, 160))
            reference = _photo_fingerprint(photo)
        changed = reference[:-1] + bytes([reference[-1] - 45])
        np.testing.assert_array_equal(_photo_variant_scores([reference, changed], reference), [1.0, 0.0])

    def test_worker_drops_inflight_work_on_disabling(self):
        source, _ = self.photo("one", (240, 20, 0))
        second, _ = self.photo("two", (55, 180, 0))
        third, _ = self.photo("three", (160, 10, 1))
        entered = threading.Event()
        release = threading.Event()

        class DeferredEncoder(ColourEncoder):
            def encode(self, image):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("In-flight encode was not released")
                return super().encode(image)

        service = self.service(DeferredEncoder)
        self.addCleanup(release.set)
        service.set_enabled(True)
        self.assertTrue(entered.wait(5))
        self.assertTrue(service.drain_library_reads(0.1))
        self.assertEqual(service.set_enabled(False)["state"], "disabled")
        release.set()
        service.stop()
        self.assertEqual(service.status()["indexed"], 0)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == 3)
        self.assertEqual(service.status()["total"], 3)
        self.assertEqual(set(self.ids(service.similar(source))), {second, third})

    def test_preserves_and_searches_existing_vectors_past_fifty_thousand(self):
        service = self.service(vector_dimensions=2, fingerprints=False)
        count = 50_002
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                """
                INSERT INTO image(id, path, directory, filename, content_hash, processed_at)
                VALUES (?, ?, '/', 'photo.jpg', ?, 'now')
            """,
                ((i, f"/photos/{i}.jpg", str(i)) for i in range(1, count + 1)),
            )
            conn.executemany(
                """
                INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, '/', 'photo.jpg')
            """,
                ((i, f"/photos/{i}.jpg") for i in range(1, count + 1)),
            )
        vector = np.array([1.0, 0.0], dtype="<f2").tobytes()
        self.data_root.mkdir(exist_ok=True)
        service._initialize_index()
        with closing(service._connect_index()) as conn, conn:
            conn.executemany(
                """
                INSERT INTO photo_vector(image_id, content_hash, encoder_version, vector, retry_after)
                VALUES (?, ?, ?, ?, NULL)
            """,
                ((i, str(i), ColourEncoder.version, vector) for i in range(1, count + 1)),
            )
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready" and status["indexed"] == count)
        self.assertEqual(service.status()["indexed"], count)
        self.assertEqual(self.ids(service.similar(count - 1, limit=2)), [1, 2])
        self.assertEqual(self.ids(service.similar(count - 1, eligible_ids={count})), [count])

    def test_low_disk_blocks_index_writes_and_keeps_stored_vectors_searchable(self):
        image_id, _ = self.photo("already-indexed", (255, 0, 0))
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready")
        service.stop()
        with patch("backend.services.visual_search.shutil.disk_usage", return_value=Mock(free=0)):
            service._disk_checked = 0
            service._index_cycle()
        self.assertTrue(service.status()["storage_limited"])
        self.assertEqual(service.status()["state"], "partial")
        self.assertEqual(service.status()["indexed"], 1)
        self.assertEqual(self.ids(service.similar(image_id)), [])

    def test_source_retry_includes_all_pages_and_excludes_sibling_directory(self):
        service = self.service(fingerprints=False)
        count = 1026
        with closing(schema.get_conn()) as conn, conn:
            paths = [f"/media/photos/{i}.jpg" for i in range(1, count)]
            paths.append("/media/photos-old/other.jpg")
            conn.executemany(
                """
                INSERT INTO image(id, path, directory, filename, content_hash, processed_at)
                VALUES (?, ?, '/media', 'photo.jpg', ?, 'now')
            """,
                ((i, path, str(i)) for i, path in enumerate(paths, 1)),
            )
            conn.executemany(
                """
                INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, '/media', 'photo.jpg')
            """,
                enumerate(paths, 1),
            )
        self.data_root.mkdir(exist_ok=True)
        service._initialize_index()
        with closing(service._connect_index()) as conn, conn:
            conn.executemany(
                """
                INSERT INTO photo_vector(image_id, content_hash, encoder_version, retry_after)
                VALUES (?, ?, ?, 900)
            """,
                ((i, str(i), ColourEncoder.version) for i in range(1, count + 1)),
            )
        with patch.object(service, "wake"):
            service.set_enabled(True)
            service.retry_source(self.generation, "/media/photos")
            service._drain_source_retries(service._request_state())
        with closing(service._connect_index()) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT retry_after, count(*) FROM photo_vector GROUP BY retry_after ORDER BY retry_after"
                ).fetchall(),
                [(0.0, count - 1), (900.0, 1)],
            )

    def test_reads_use_a_readonly_connection_and_drain_for_library_restore(self):
        service = self.service(idle=lambda: False)
        service.set_enabled(True)
        old_generation = self.generation
        with service.library_read(old_generation) as conn:
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                conn.execute("DELETE FROM image")
            self.assertFalse(service.drain_library_reads(0.01))
        self.assertTrue(service.drain_library_reads(0.1))

        self.generation += 1
        with patch(
            "backend.services.visual_search.sqlite3.connect", side_effect=AssertionError("Unexpected database access")
        ):
            with self.assertRaises(VisualSearchError) as error, service.library_read(old_generation):
                self.fail("An expired library lease opened a connection")
            self.assertEqual(error.exception.status_code, 409)

    def test_paused_status_can_retry_after_a_library_write_lock(self):
        self.data_root.mkdir()
        (self.data_root / "visual-search-settings.json").write_text(
            '{"enabled": true, "paused": true}',
            encoding="utf-8",
        )
        service = self.service()
        with closing(sqlite3.connect(schema.DB_PATH)) as writer:
            writer.execute("PRAGMA journal_mode = DELETE")
            writer.execute("BEGIN EXCLUSIVE")
            with self.assertRaises(VisualSearchError) as error:
                service.status()
            self.assertEqual(error.exception.status_code, 409)
            writer.rollback()
        self.assertEqual(service.status()["state"], "paused")

    def test_interrupted_index_cycle_retries_when_foreground_clears(self):
        self.photo("one", (240, 20, 0))
        self.photo("two", (55, 180, 0))
        foreground_cleared = threading.Event()
        foreground_cleared.set()

        class InterruptedEncoder(ColourEncoder):
            def encode(self, image):
                foreground_cleared.clear()
                return super().encode(image)

        service = self.service(InterruptedEncoder, idle=foreground_cleared.is_set)
        with patch.object(service, "_start_scan", wraps=service._start_scan) as start_scan:
            service.set_enabled(True)
            self.wait(service, lambda status: status["state"] == "pending" and status["indexed"] == 1)
            foreground_cleared.set()
            self.wait(service, lambda status: status["indexed"] == 2)
            self.assertEqual(start_scan.call_count, 1)

    def test_parallel_index_publishes_out_of_order_and_prioritizes_text(self):
        colours = (65, 92, 130, 180)
        ids = [self.photo(f"photo-{red}", (red, 220 - red, 10))[0] for red in colours]
        entered = {red: threading.Event() for red in colours}
        releases = {red: threading.Event() for red in colours}
        calls = Counter()
        idle = threading.Event()

        class TextEncoder(ColourEncoder):
            def encode(self, image):
                red = image.getpixel((0, 0))[0]
                calls[red] += 1
                entered[red].set()
                if not releases[red].wait(5):
                    raise AssertionError("In-flight encode was not released")
                return super().encode(image)

            def encode_text(self, texts):
                if texts != ["Rot"]:
                    raise AssertionError(f"Unexpected query: {texts}")
                vector = np.zeros(1280, dtype=np.float32)
                vector[0] = 3
                return [vector]

        service = self.service(
            TextEncoder, idle.is_set, index_name="semantic-test", fingerprints=False, parallelism=lambda: 4
        )
        for release in releases.values():
            self.addCleanup(release.set)
        with patch(
            "backend.services.visual_search._photo_fingerprint", side_effect=AssertionError("Fingerprint was used")
        ):
            service.set_enabled(True)
            self.assertEqual(service.search_text(" Rot ")["coverage"], {"indexed": 0, "total": 4})
            idle.set()
            service.wake()
            self.assertTrue(all(event.wait(5) for event in entered.values()))
            releases[colours[-1]].set()
            self.wait(service, lambda status: status["indexed"] == 1)
            result = service.search_text("Rot", eligible_ids=[ids[0], ids[-1], ids[-1]])
            self.assertEqual(self.ids(result), [ids[-1]])
            self.assertEqual(result["coverage"], {"indexed": 1, "total": 2})
            self.assertNotIn("is_variant", result["items"][0])

            for release in releases.values():
                release.set()
            self.wait(service, lambda status: status["state"] == "ready")
            service.set_paused(True)
            self.assertEqual(self.ids(service.search_text("Rot", limit=2)), ids[-1:-3:-1])
            self.assertEqual(calls, Counter({red: 1 for red in colours}))
            self.assertFalse((self.data_root / "visual-search.sqlite").exists())
            with closing(sqlite3.connect(self.data_root / "semantic-test.sqlite")) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM photo_vector").fetchone()[0], 4)
                self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='photo_fingerprint'").fetchone())

    def test_rejected_work_slot_and_restore_do_not_publish_stale_results(self):
        self.photo("old", (1, 150, 200))
        denied = threading.Event()
        can_run = threading.Event()
        idle = threading.Event()
        idle.set()
        entered = threading.Event()
        release = threading.Event()
        publication_checked = threading.Event()

        @contextmanager
        def reserve():
            if not can_run.is_set():
                denied.set()
            yield can_run.is_set()

        class DeferredEncoder(ColourEncoder):
            def encode(self, image):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("In-flight encode was not released")
                return super().encode(image)

        service = self.service(
            DeferredEncoder, idle.is_set, fingerprints=False, parallelism=lambda: 2, work_slot=reserve
        )
        self.addCleanup(release.set)
        save = service._save_vectors

        def observe_save(*args):
            try:
                return save(*args)
            finally:
                publication_checked.set()

        with patch.object(service, "_save_vectors", side_effect=observe_save):
            service.set_enabled(True)
            self.assertTrue(denied.wait(5))
            self.assertFalse(entered.is_set())
            self.assertEqual(service.status()["unavailable"], 0)
            can_run.set()
            self.assertTrue(entered.wait(5))
            idle.clear()
            self.generation += 1
            self.assertTrue(service.drain_library_reads(0.1))
            release.set()
            self.assertTrue(publication_checked.wait(5))
            self.assertEqual(service.status()["indexed"], 0)
            with closing(sqlite3.connect(self.data_root / "visual-search.sqlite")) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM photo_vector").fetchone()[0], 0)
        service.set_paused(True)
        self.assertEqual(service.clear_index()["state"], "paused")
        self.assertFalse((self.data_root / "visual-search.sqlite").exists())

    def test_broken_lazy_model_does_not_mark_photos_unavailable(self):
        self.photo("readable", (220, 100, 8))

        class BrokenEncoder(ColourEncoder):
            def encode(self, image):
                raise ValueError("Malformed model weights")

        service = self.service(BrokenEncoder, fingerprints=False)
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "unavailable")
        self.assertEqual(service.status()["unavailable"], 0)
