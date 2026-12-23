import os
import tempfile
import unicodedata
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import filename_rename, storage
from backend.services.filename_format import build_person_filename_preview


class FilenamePersonNameFormTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.photos = Path(folder.name) / "photos"
        self.photos.mkdir()
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)
        self.next_face = 1

    def add_person(self, name, first=None, last=None, nickname=None):
        with closing(schema.get_conn()) as conn, conn:
            person_id = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
            conn.execute(
                """UPDATE person SET first_name = ?, last_name = ?, nickname = ?, name_parts_basis = name
                   WHERE id = ?""",
                (first, last, nickname, person_id),
            )
            conn.execute("INSERT INTO cluster(id, person_id) VALUES (?, ?)", (person_id, person_id))
        return person_id

    def add_photo(self, filename, *person_ids):
        path = self.photos / filename
        path.write_bytes(os.urandom(64))
        with closing(schema.get_conn()) as conn, conn:
            values = (str(path), str(self.photos), filename)
            image_id = conn.execute(
                "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                values,
            ).lastrowid
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (image_id, *values),
            )
            for position, person_id in enumerate(person_ids):
                conn.execute(
                    """INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
                       VALUES (?, ?, ?, 'active', ?, 0, 10, 10)""",
                    (self.next_face, image_id, person_id, float(position * 20)),
                )
                self.next_face += 1
        return image_id

    def set_form(self, form):
        storage.set_filename_person_name_form(form)

    def proposals(self):
        storage.app_cache.clear()
        candidates, _ = filename_rename.list_filename_rename_candidates(limit=None)
        return {candidate["current_filename"]: candidate for candidate in candidates}

    def proposed(self):
        return {name: candidate["proposed_filename"] for name, candidate in self.proposals().items()}

    def rename_all(self):
        storage.app_cache.clear()
        result = filename_rename.rename_image_locations_to_match_people(rename_all=True)
        self.assertEqual(result["error_count"], 0, result)
        return result

    def suffix(self, image_id):
        with closing(schema.get_conn()) as conn:
            return conn.execute(
                "SELECT filename, person_name_suffix FROM image_location WHERE image_id = ?",
                (image_id,),
            ).fetchone()

    def test_three_forms_with_fallbacks(self):
        anna = self.add_person("Anna Maria Müller", "Anna Maria", "Müller", "Anni")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        oma = self.add_person("Oma", nickname="Oma")
        mueller = self.add_person("Frau Müller", last="Müller", nickname=None)
        self.add_photo("IMG_1.jpg", anna, tom, oma, mueller, anna)

        expected = {
            "full": "IMG_1 Anna Maria Müller, Tom Schmidt, Oma, Frau Müller.jpg",
            "first": "IMG_1 Anna, Tom, Oma, Müller.jpg",
            "nickname": "IMG_1 Anni, Tom, Oma, Müller.jpg",
        }
        for form, filename in expected.items():
            with self.subTest(form=form):
                self.set_form(form)
                candidate = self.proposals()["IMG_1.jpg"]
                self.assertEqual(candidate["proposed_filename"], filename)
                self.assertEqual(
                    candidate["detected_person_full_names"], ["Anna Maria Müller", "Tom Schmidt", "Oma", "Frau Müller"]
                )
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)

    def test_equal_forms_in_one_photo_are_told_apart_without_a_dot(self):
        anna_m = self.add_person("Anna Müller", "Anna", "Müller")
        anna_s = self.add_person("Anna Schmidt", "Anna", "Schmidt")
        kai = self.add_person("Kai P.", "Kai", "P.")
        kai_p = self.add_person("Kai Peters", "Kai", "Peters")
        self.add_photo("both.jpg", anna_m, anna_s)
        self.add_photo("one.jpg", anna_s)
        self.add_photo("kai.jpg", kai, kai_p)
        self.set_form("first")
        self.assertEqual(
            self.proposed(),
            {
                "both.jpg": "both Anna M, Anna S.jpg",
                "one.jpg": "one Anna.jpg",
                "kai.jpg": "kai Kai P., Kai Pe.jpg",
            },
        )

    def test_switching_full_to_first_replaces_the_stored_block(self):
        anna = self.add_person("Anna Müller", "Anna", "Müller")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        image_id = self.add_photo("IMG.jpg", anna, tom)
        self.rename_all()
        self.assertEqual(
            tuple(self.suffix(image_id)), ("IMG Anna Müller, Tom Schmidt.jpg", " Anna Müller, Tom Schmidt")
        )
        self.assertEqual(self.proposed(), {})

        self.set_form("first")
        self.assertEqual(self.proposed(), {"IMG Anna Müller, Tom Schmidt.jpg": "IMG Anna, Tom.jpg"})
        self.rename_all()
        self.assertEqual(tuple(self.suffix(image_id)), ("IMG Anna, Tom.jpg", " Anna, Tom"))
        self.assertEqual(self.proposed(), {})

        self.set_form("full")
        self.assertEqual(self.proposed(), {"IMG Anna, Tom.jpg": "IMG Anna Müller, Tom Schmidt.jpg"})

    def test_switching_full_to_first_without_a_stored_block_uses_the_parser(self):
        anna = self.add_person("Anna Müller", "Anna", "Müller")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        self.add_photo("IMG Anna Müller, Tom Schmidt.jpg", anna, tom)
        self.add_photo("Party Anna Müller.jpg", anna, tom)
        self.add_photo("Besuch bei Gerda.jpg", tom)
        self.set_form("first")
        self.assertEqual(
            self.proposed(),
            {
                "IMG Anna Müller, Tom Schmidt.jpg": "IMG Anna, Tom.jpg",
                "Party Anna Müller.jpg": "Party Anna, Tom.jpg",
                "Besuch bei Gerda.jpg": "Besuch bei Gerda Tom.jpg",
            },
        )

    def test_length_limited_block_is_recognized_after_switching(self):
        stem = "x" * 230
        anna = self.add_person("Anna Müller", "Anna", "Müller")
        tom = self.add_person("Tom Schmidtbauer-Langenfeld", "Tom", "Schmidtbauer-Langenfeld")
        image_id = self.add_photo(f"{stem}.jpg", anna, tom)
        with patch.object(filename_rename, "_rename_filename_limit", return_value=255):
            candidate = self.proposals()[f"{stem}.jpg"]
            self.assertEqual(candidate["omitted_person_count"], 1)
            self.rename_all()
            self.assertEqual(self.suffix(image_id)["person_name_suffix"], " Anna Müller")
            self.assertEqual(self.proposed(), {})
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE image_location SET person_name_suffix = NULL")
            self.set_form("first")
            self.assertEqual(self.proposed(), {f"{stem} Anna Müller.jpg": f"{stem} Anna, Tom.jpg"})

    def test_stored_block_follows_nickname_changes_reassignment_and_empty_separator(self):
        anna = self.add_person("Anna Müller", "Anna", "Müller", "Anni")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        image_id = self.add_photo("IMG.jpg", anna)
        self.set_form("nickname")
        self.rename_all()
        self.assertEqual(self.suffix(image_id)["filename"], "IMG Anni.jpg")

        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person SET nickname = 'Hanni' WHERE id = ?", (anna,))
        self.assertEqual(self.proposed(), {"IMG Anni.jpg": "IMG Hanni.jpg"})
        self.rename_all()

        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET cluster_id = ? WHERE image_id = ?", (tom, image_id))
        self.assertEqual(self.proposed(), {"IMG Hanni.jpg": "IMG Tom.jpg"})
        self.rename_all()

        storage.set_filename_person_block_separator("")
        self.assertEqual(self.proposed(), {"IMG Tom.jpg": "IMGTom.jpg"})
        self.rename_all()
        self.assertEqual(tuple(self.suffix(image_id)), ("IMGTom.jpg", "Tom"))
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET cluster_id = ? WHERE image_id = ?", (anna, image_id))
        self.assertEqual(self.proposed(), {"IMGTom.jpg": "IMGHanni.jpg"})
        self.rename_all()
        self.assertEqual(tuple(self.suffix(image_id)), ("IMGHanni.jpg", "Hanni"))
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person SET nickname = 'Anni' WHERE id = ?", (anna,))
        self.assertEqual(self.proposed(), {"IMGHanni.jpg": "IMGAnni.jpg"})

    def test_nickname_word_in_filename_is_untouched_in_full_mode(self):
        gerda = self.add_person("Gerda Schmidt", "Gerda", "Schmidt", "Oma")
        self.add_photo("Besuch bei Oma.jpg", gerda)
        self.assertEqual(self.proposed(), {"Besuch bei Oma.jpg": "Besuch bei Oma Gerda Schmidt.jpg"})

    def test_legacy_short_appendices_are_replaced_on_disk(self):
        anna = self.add_person("Anna Maria Müller", "Anna Maria", "Müller", "Anni")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        other_anna = self.add_person("Anna Sommer", "Anna", "Sommer")
        photos = (
            ("IMG_1 Anna.jpg", "IMG_1", (anna,), ["Anna"]),
            ("IMG_2-Anni.JPG", "IMG_2", (anna,), ["Anni"]),
            ("IMG_3_Anna Maria_Tom.jpg", "IMG_3", (anna, tom), ["Anna Maria", "Tom"]),
            ("IMG_4_Anna Tom Schmidt.jpg", "IMG_4", (anna, tom), ["Anna", "Tom Schmidt"]),
            ("IMG_5 -- Anna . Tom.jpg", "IMG_5 --", (anna, tom), ["Anna", "Tom"]),
            ("IMG_6_Anna und Tom.jpg", "IMG_6", (anna, tom), ["Anna", "Tom"]),
            ("IMG_7 Anna M, Anna S..jpg", "IMG_7", (anna, other_anna), ["Anna M", "Anna S."]),
            ("IMG_8 Müller.jpg", "IMG_8", (anna,), ["Müller"]),
            ("IMG_9 Anna Müller.jpg", "IMG_9", (anna,), ["Anna Müller"]),
            ("IMG_10 Anna M..jpg", "IMG_10", (anna,), ["Anna M."]),
            ("IMG_11 Anni Mü.jpg", "IMG_11", (anna,), ["Anni Mü"]),
        )
        proposals = {}
        names = {anna: "Anna Maria Müller", tom: "Tom Schmidt", other_anna: "Anna Sommer"}
        for filename, root, people, suffix in photos:
            image_id = self.add_photo(filename, *people)
            new_suffix = " " + ", ".join(names[person] for person in people)
            target = root + new_suffix + Path(filename).suffix
            proposals[filename] = (image_id, suffix, target, new_suffix)

        candidates = self.proposals()
        self.assertEqual(candidates.keys(), proposals.keys())
        for filename, (_, suffix, target, _) in proposals.items():
            with self.subTest(filename=filename):
                self.assertEqual(candidates[filename]["current_suffix_person_names"], suffix)
                self.assertEqual(candidates[filename]["proposed_filename"], target)

        self.rename_all()
        for filename, (image_id, _, target, new_suffix) in proposals.items():
            with self.subTest(filename=filename):
                self.assertFalse((self.photos / filename).exists())
                self.assertTrue((self.photos / target).is_file())
                self.assertEqual(tuple(self.suffix(image_id)), (target, new_suffix))
        self.assertEqual(self.proposed(), {})

    def test_separated_short_suffix_is_replaced_when_the_new_separator_is_empty(self):
        anna = self.add_person("Anna Müller", "Anna", "Müller")
        self.add_photo("IMG Anna.jpg", anna)
        self.add_photo("SchonPassendAnna Müller.jpg", anna)
        storage.set_filename_person_block_separator("")
        self.assertEqual(self.proposed(), {"IMG Anna.jpg": "IMGAnna Müller.jpg"})
        self.rename_all()
        self.assertEqual(self.proposed(), {})

    def test_appendices_from_earlier_versions_are_recognized(self):
        anna = self.add_person("Anna Müller", "Anna", "Müller", "Anni")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        self.add_person("Ben Becker", "Ben", "Becker")
        kai = self.add_person("Kai P.", "Kai", "P.")
        photos = {
            "IMG_1 Anna Müller, Tom Schmidt.jpg": (anna, tom),
            "IMG_2 Anna Müller.jpg": (anna, tom),
            "IMG_3 Tom Schmidt, Anna Müller.jpg": (anna, tom),
            "IMG_4 Anna Müller, Ben Becker.jpg": (anna,),
            "IMG_5 Anna Müller und Tom Schmidt.jpg": (anna, tom),
            "IMG_6 - Anna Müller, Tom Schmidt.jpg": (anna, tom),
            "IMG_7_Anna Müller_Tom Schmidt.jpg": (anna, tom),
            "IMG_8 anna müller, tom schmidt.jpg": (anna, tom),
            "IMG_9 Kai P..jpg": (kai,),
            unicodedata.normalize("NFD", "IMG_10 Anna Müller.jpg"): (anna,),
            "IMG_13 Anna, Tom.jpg": (anna, tom),
        }
        for filename, people in photos.items():
            self.add_photo(filename, *people)
        nfd = unicodedata.normalize("NFD", "IMG_10 Anna Müller.jpg")
        self.assertEqual(
            self.proposed(),
            {
                "IMG_2 Anna Müller.jpg": "IMG_2 Anna Müller, Tom Schmidt.jpg",
                "IMG_3 Tom Schmidt, Anna Müller.jpg": "IMG_3 Anna Müller, Tom Schmidt.jpg",
                "IMG_4 Anna Müller, Ben Becker.jpg": "IMG_4 Anna Müller.jpg",
                "IMG_5 Anna Müller und Tom Schmidt.jpg": "IMG_5 Anna Müller, Tom Schmidt.jpg",
                "IMG_7_Anna Müller_Tom Schmidt.jpg": "IMG_7 Anna Müller, Tom Schmidt.jpg",
                "IMG_8 anna müller, tom schmidt.jpg": "IMG_8 Anna Müller, Tom Schmidt.jpg",
                "IMG_13 Anna, Tom.jpg": "IMG_13 Anna Müller, Tom Schmidt.jpg",
            },
        )
        self.set_form("first")
        self.assertEqual(
            self.proposed(),
            {
                "IMG_1 Anna Müller, Tom Schmidt.jpg": "IMG_1 Anna, Tom.jpg",
                "IMG_2 Anna Müller.jpg": "IMG_2 Anna, Tom.jpg",
                "IMG_3 Tom Schmidt, Anna Müller.jpg": "IMG_3 Anna, Tom.jpg",
                "IMG_4 Anna Müller, Ben Becker.jpg": "IMG_4 Anna.jpg",
                "IMG_5 Anna Müller und Tom Schmidt.jpg": "IMG_5 Anna, Tom.jpg",
                "IMG_6 - Anna Müller, Tom Schmidt.jpg": "IMG_6 - Anna, Tom.jpg",
                "IMG_7_Anna Müller_Tom Schmidt.jpg": "IMG_7 Anna, Tom.jpg",
                "IMG_8 anna müller, tom schmidt.jpg": "IMG_8 Anna, Tom.jpg",
                "IMG_9 Kai P..jpg": "IMG_9 Kai.jpg",
                nfd: "IMG_10 Anna.jpg",
            },
        )
        self.set_form("nickname")
        self.assertEqual(self.proposed()["IMG_13 Anna, Tom.jpg"], "IMG_13 Anni, Tom.jpg")

    def test_names_in_the_original_text_stay_untouched(self):
        anna = self.add_person("Anna Müller", "Anna", "Müller")
        tom = self.add_person("Tom Schmidt", "Tom", "Schmidt")
        ben = self.add_person("Ben Becker", "Ben", "Becker")
        self.add_photo("Ausflug mit Tom Anna Müller, Tom Schmidt.jpg", anna, tom)
        self.add_photo("Ausflug mit Tom Anna Müller.jpg", anna, tom)
        self.add_photo("Urlaub mit Ben Becker.jpg", anna)
        self.add_photo("Anna Müller Geburtstag.jpg", anna)
        self.assertEqual(
            self.proposed(),
            {
                "Ausflug mit Tom Anna Müller.jpg": "Ausflug mit Tom Anna Müller, Tom Schmidt.jpg",
                "Urlaub mit Ben Becker.jpg": "Urlaub mit Ben Becker Anna Müller.jpg",
                "Anna Müller Geburtstag.jpg": "Anna Müller Geburtstag Anna Müller.jpg",
            },
        )
        self.assertTrue(ben)


class StoredSuffixPreviewTest(unittest.TestCase):
    def test_stored_suffix_needs_a_remaining_root(self):
        options = {"block_separator": " ", "joiner": ", "}
        preview = build_person_filename_preview("Anna.jpg", ["Tom"], stored_suffix="Anna", **options)
        self.assertEqual(preview["proposed_filename"], "Anna Tom.jpg")
        preview = build_person_filename_preview("IMG Anna.jpg", ["Tom"], stored_suffix=" Anna", **options)
        self.assertEqual((preview["proposed_filename"], preview["person_name_suffix"]), ("IMG Tom.jpg", " Tom"))
        self.assertIsNone(build_person_filename_preview("IMG Tom.jpg", ["Tom"], stored_suffix=" Tom", **options))


if __name__ == "__main__":
    unittest.main()
