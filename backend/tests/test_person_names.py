import json
import random
import tempfile
import unicodedata
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, Response

from backend import app
from backend.db import schema
from backend.services import storage

from backend.services.person_names import (
    compute_person_labels,
    person_label_key,
    person_search_text,
    split_person_name,
)
from backend.tests.router_endpoints import person_endpoints

CASES = json.loads((Path(__file__).parent / "fixtures" / "person_name_split_cases.json").read_text(encoding="utf-8"))


def person(person_id, first=None, last=None, nickname=None, name=None):
    return {
        "id": person_id,
        "first_name": first,
        "last_name": last,
        "nickname": nickname,
        "name": name or " ".join(part for part in (first, last) if part) or nickname,
    }


class SplitPersonNameTest(unittest.TestCase):
    def test_fixture_cases(self):
        for case in CASES:
            for form in ("NFC", "NFD"):
                with self.subTest(input=case["input"], form=form):
                    parts = split_person_name(unicodedata.normalize(form, case["input"]))
                    self.assertEqual(
                        (parts.first, parts.last, parts.nickname, parts.needs_review),
                        (case["first"], case["last"], case["nickname"], case["review"]),
                    )

    def test_every_split_keeps_at_least_one_part(self):
        for text in ("(Schule)", "Dr.", "Frau", "„Hanni“", "Müller,", ",", "a, b, c"):
            with self.subTest(text=text):
                parts = split_person_name(text)
                self.assertTrue(parts.first or parts.last or parts.nickname)


class PersonLabelTest(unittest.TestCase):
    def labels(self, *people, **options):
        result = compute_person_labels(people, **options)
        return [result[item["id"]] for item in people]

    def test_plan_examples(self):
        examples = [
            ([person(1, "Anna", "Müller"), person(2, "Tom", "Schmidt")], ["Anna", "Tom"]),
            ([person(1, "Anna", "Müller"), person(2, "Anna", "Schmidt")], ["Anna M.", "Anna S."]),
            (
                [person(1, "Anna", "Müller"), person(2, "Anna", "Maier"), person(3, "Anna", "Schmidt")],
                ["Anna Mü.", "Anna Ma.", "Anna S."],
            ),
            ([person(1, "Anna", "Müller"), person(2, "Anna")], ["Anna M.", "Anna"]),
            (
                [person(1, "Anna", "Müller"), person(2, "Anna", "Müller-Schmidt")],
                ["Anna Müller", "Anna Müller-S."],
            ),
            ([person(1, "Anna", "von Berg"), person(2, "Anna", "Becker")], ["Anna von Berg", "Anna Bec."]),
            (
                [person(1, "Johanna", "Müller", "Anna"), person(2, "Anna", "Müller")],
                ["Anna (Johanna Müller)", "Anna Müller"],
            ),
            ([person(1, "Max", "Mustermann", "Mäx"), person(2, "Max", "Meyer")], ["Mäx", "Max"]),
            (
                [person(1, "Anna", "Müller", name="Anna Müller (Oma)"), person(2, "Anna", "Müller")],
                ["Anna Müller (Oma)", "Anna Müller"],
            ),
            ([person(1, nickname="Oma Gerda")], ["Oma Gerda"]),
        ]
        for people, expected in examples:
            with self.subTest(people=[item["name"] for item in people]):
                self.assertEqual(self.labels(*people), expected)

    def test_labels_use_the_given_name_without_middle_names(self):
        self.assertEqual(
            self.labels(person(1, "Anna Maria", "Müller"), person(2, "Hans-Peter", "Schmidt")),
            ["Anna", "Hans-Peter"],
        )
        self.assertEqual(
            self.labels(
                person(1, "Anna Maria", "Müller", name="Anna Maria Müller"),
                person(2, "Anna", "Müller", name="Anna Müller"),
            ),
            ["Anna Maria Müller", "Anna Müller"],
        )
        self.assertEqual(
            self.labels(person(1, "Anna Maria", "Müller"), person(2, "Anna", "Schmidt")),
            ["Anna M.", "Anna S."],
        )

    def test_filename_variant_omits_the_abbreviation_dot_but_keeps_stored_text(self):
        people = [person(1, "Anna", "Müller"), person(2, "Anna", "Schmidt"), person(3, "Kai", "P.")]
        self.assertEqual(self.labels(*people, base="first", abbreviation_dot=False), ["Anna M", "Anna S", "Kai"])
        people = [person(1, "Kai", "P."), person(2, "Kai", "Peters")]
        self.assertEqual(self.labels(*people, base="first", abbreviation_dot=False), ["Kai P.", "Kai Pe"])

    def test_graphemes_and_separators(self):
        people = [person(1, "Anna", "O'Brien"), person(2, "Anna", "Ostermann")]
        self.assertEqual(self.labels(*people), ["Anna O'B.", "Anna Os."])
        nfd = unicodedata.normalize("NFD", "Müller")
        people = [person(1, "Anna", nfd), person(2, "Anna", "Mürz-Albers")]
        self.assertEqual(self.labels(*people), ["Anna Mül.", "Anna Mür."])

    def test_closing_pass_and_numbering(self):
        people = [person(1, "Anna", "Müller"), person(2, "Anna", "Schmidt"), person(3, nickname="Anna M.", name="Anni")]
        labels = self.labels(*people)
        self.assertEqual(labels, ["Anna Müller", "Anna S.", "Anni"])
        people = [person(1, nickname="Änna", name="Änna"), person(2, nickname="ÄNNA", name="ÄNNA")]
        self.assertEqual(self.labels(*people), ["Änna", "ÄNNA (2)"])

    def test_random_people_always_get_unique_labels(self):
        generator = random.Random(20261209)
        firsts = ["Anna", "anna", "Tom", "Änna", "Max", None]
        lasts = ["Müller", "Mueller", "Müller-Schmidt", "von Berg", "Berg", "M.", "Maier", "O'Brien", None]
        nicknames = [None, None, None, "Anna", "Anna M.", "Oma", "Max M."]
        for _ in range(300):
            people = []
            used_names = set()
            for person_id in range(1, generator.randint(1, 12) + 1):
                first, last, nickname = (generator.choice(values) for values in (firsts, lasts, nicknames))
                if not (first or last or nickname):
                    first = "Anna"
                name = " ".join(part for part in (first, last) if part) or nickname
                if generator.random() < 0.2:
                    name = f"{name} ({person_id})"
                if name.casefold() in used_names:
                    name = f"{name} {person_id}"
                used_names.add(name.casefold())
                people.append(person(person_id, first, last, nickname, name))
            for options in ({}, {"base": "first", "abbreviation_dot": False}):
                labels = compute_person_labels(people, **options)
                keys = [person_label_key(label) for label in labels.values()]
                self.assertEqual(len(keys), len(set(keys)), (people, labels))
                self.assertEqual(set(labels), {item["id"] for item in people})

    def test_search_text_folds_case_and_accents(self):
        text = person_search_text("Anna", "Müller", None, "Anna Müller")
        self.assertIn("ller", text)
        self.assertIn("mu", text)


class PersonNameDatabaseTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)

    def person(self, person_id):
        with closing(schema.get_conn()) as conn:
            return dict(conn.execute("SELECT * FROM person WHERE id = ?", (person_id,)).fetchone())

    def install_name_probe(self):
        """Record every UPDATE OF name, even one that writes the same value."""
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("CREATE TABLE name_probe (person_id INTEGER)")
            conn.execute(
                """CREATE TRIGGER name_probe_update AFTER UPDATE OF name ON person
                   BEGIN INSERT INTO name_probe VALUES (NEW.id); END"""
            )

    def side_effects(self):
        with closing(schema.get_conn()) as conn:
            return (
                conn.execute("SELECT COUNT(*) FROM name_probe").fetchone()[0],
                conn.execute("SELECT generation FROM person_suggestion_state").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM face_action_history").fetchone()[0],
            )

    def test_migration_splits_old_library_without_touching_names(self):
        names = ["Anna Maria Müller", unicodedata.normalize("NFD", "Jürgen Weiß"), " Oma Gerda", "Kai P."]
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany("INSERT INTO person(id, name) VALUES (?, ?)", list(enumerate(names, 1)))
            for column in ("first_name", "last_name", "nickname", "name_parts_basis", "name_needs_review"):
                conn.execute(f"ALTER TABLE person DROP COLUMN {column}")
        self.install_name_probe()
        before = self.side_effects()

        schema.init_db(scan_sources=False)
        schema.init_db(scan_sources=False)

        self.assertEqual(self.side_effects(), before)
        stored = [self.person(person_id) for person_id in range(1, 5)]
        self.assertEqual([person["name"].encode() for person in stored], [name.encode() for name in names])
        self.assertEqual(
            [(p["first_name"], p["last_name"], p["nickname"], p["name_needs_review"]) for p in stored],
            [
                ("Anna Maria", "Müller", None, 1),
                ("Jürgen", "Weiß", None, 0),
                ("Gerda", None, "Oma Gerda", 1),
                ("Kai", "P.", None, 0),
            ],
        )
        self.assertTrue(all(p["name_parts_basis"] == p["name"] for p in stored))

    def test_rename_by_an_older_version_is_split_again(self):
        person_id = self.create("Tom Schmidt")
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person SET name = 'Thomas Maier' WHERE id = ?", (person_id,))
        schema.init_db(scan_sources=False)
        person = self.person(person_id)
        self.assertEqual(
            (person["first_name"], person["last_name"], person["name_parts_basis"]), ("Thomas", "Maier", "Thomas Maier")
        )

    def create(self, name):
        with closing(schema.get_conn()) as conn, conn:
            return storage._resolve_person_id(conn.cursor(), name)

    def test_new_person_from_assignment_is_split_and_flagged(self):
        person_id = self.create("Anna Maria Müller")
        person = self.person(person_id)
        self.assertEqual(
            (person["first_name"], person["last_name"], person["name_needs_review"]), ("Anna Maria", "Müller", 1)
        )

    def test_typed_kinship_name_is_not_flagged_but_other_doubts_stay(self):
        self.assertTrue(split_person_name("Tante Berta").needs_review)
        self.assertFalse(split_person_name("Tante Berta", entered=True).needs_review)
        self.assertFalse(split_person_name("Oma", entered=True).needs_review)
        self.assertTrue(split_person_name("Oma Anna Maria Müller", entered=True).needs_review)
        self.assertEqual(split_person_name("Tante Berta", entered=True)[:3], split_person_name("Tante Berta")[:3])
        person_id = self.create("Tante Berta")
        person = self.person(person_id)
        self.assertEqual(
            (person["first_name"], person["nickname"], person["name_needs_review"]), ("Berta", "Tante Berta", 0)
        )
        other_id = self.create("Oma Anna Maria Müller")
        self.assertEqual(self.person(other_id)["name_needs_review"], 1)

    def test_rename_to_a_kinship_name_is_not_flagged_but_migration_still_flags(self):
        person_id = self.create("Anna Müller")
        with patch.object(app, "notify_clusters_changed"), patch.object(app.person_suggestion_worker, "wake"):
            person_endpoints()["api_rename_person"](person_id, {"expected_name": "Anna Müller", "name": "Tante Berta"})
        person = self.person(person_id)
        self.assertEqual(
            (person["name"], person["nickname"], person["name_needs_review"]), ("Tante Berta", "Tante Berta", 0)
        )
        # A name written by an older version or another path is re-split without the entered mode.
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person SET name = 'Oma Gerda' WHERE id = ?", (person_id,))
        schema.init_db(scan_sources=False)
        self.assertEqual(self.person(person_id)["name_needs_review"], 1)

    def test_parts_only_patch_does_not_fire_name_triggers(self):
        person_id = self.create("Anna Maria Müller")
        self.install_name_probe()
        before = self.side_effects()
        with patch.object(app, "notify_clusters_changed") as notify:
            result = person_endpoints()["api_rename_person"](
                person_id,
                {
                    "first_name": "  Anna  ",
                    "last_name": "Maria Müller",
                    "nickname": "",
                    "expected_name": "Anna Maria Müller",
                },
            )
        notify.assert_called_once_with("person_names")
        history_action = result.pop("history_action")
        self.assertEqual(result, {"status": "ok", "person_id": person_id})
        self.assertEqual(
            (history_action["action"], history_action["previous_name"]), ("rename_person", "Anna Maria Müller")
        )
        # Only the undoable journal entry is new; name triggers stay silent.
        self.assertEqual(self.side_effects(), (*before[:2], before[2] + 1))
        person = self.person(person_id)
        self.assertEqual(
            (
                person["name"],
                person["first_name"],
                person["last_name"],
                person["nickname"],
                person["name_needs_review"],
            ),
            ("Anna Maria Müller", "Anna", "Maria Müller", None, 0),
        )
        schema.init_db(scan_sources=False)
        self.assertEqual(self.person(person_id)["last_name"], "Maria Müller")

    def test_patch_validation_and_guards(self):
        person_id = self.create("Anna Müller")
        other_id = self.create("Anna Schmidt")
        with patch.object(app, "notify_clusters_changed"), patch.object(app.person_suggestion_worker, "wake"):
            cases = [
                ({"first_name": None, "last_name": None, "nickname": None, "expected_name": "Anna Müller"}, 400),
                ({"first_name": "Anna"}, 400),
                ({"first_name": "A" * 256, "expected_name": "Anna Müller"}, 400),
                ({"first_name": 5, "expected_name": "Anna Müller"}, 400),
                ({"name_needs_review": True}, 400),
                ({"first_name": "Anna", "expected_name": "Anna Mueller"}, 409),
                ({"first_name": "Anna", "expected_name": "Anna Müller", "name": "X" * 256}, 400),
            ]
            for payload, status in cases:
                with self.subTest(payload=payload), self.assertRaises(HTTPException) as error:
                    person_endpoints()["api_rename_person"](person_id, payload)
                self.assertEqual(error.exception.status_code, status)
            with self.assertRaises(HTTPException) as conflict:
                person_endpoints()["api_rename_person"](
                    person_id,
                    {
                        "first_name": "Anna",
                        "last_name": "Schmidt",
                        "expected_name": "Anna Müller",
                        "name": "anna schmidt",
                        "expected_target_person_id": None,
                    },
                )
            self.assertEqual(conflict.exception.status_code, 409)
            self.assertEqual(conflict.exception.detail["conflict"], {"id": other_id, "name": "Anna Schmidt"})
            self.assertEqual(self.person(person_id)["name"], "Anna Müller")

            renamed = person_endpoints()["api_rename_person"](
                person_id,
                {
                    "first_name": "Anna",
                    "last_name": "Müller",
                    "nickname": "Anni",
                    "expected_name": "Anna Müller",
                    "name": "Anna Müller (Oma)",
                },
            )
            self.assertEqual(renamed["person_id"], person_id)
            person = self.person(person_id)
            self.assertEqual(
                (person["name"], person["nickname"], person["name_parts_basis"]),
                ("Anna Müller (Oma)", "Anni", "Anna Müller (Oma)"),
            )

            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE person SET first_name = 'Zweite', name_needs_review = 1 WHERE id = ?", (other_id,))
            merged = person_endpoints()["api_rename_person"](
                person_id,
                {
                    "first_name": "Ignoriert",
                    "expected_name": "Anna Müller (Oma)",
                    "name": "Anna Schmidt",
                    "expected_target_person_id": other_id,
                },
            )
            self.assertEqual(merged["person_id"], other_id)
            self.assertEqual(self.person(other_id)["first_name"], "Zweite")

            person_endpoints()["api_rename_person"](other_id, {"name_needs_review": False})
            self.assertEqual(self.person(other_id)["name_needs_review"], 0)

    def test_guarded_rename_without_parts_keeps_the_new_review_mark(self):
        person_id = self.create("Anna Müller")
        with patch.object(app, "notify_clusters_changed"), patch.object(app.person_suggestion_worker, "wake"):
            person_endpoints()["api_rename_person"](
                person_id, {"expected_name": "Anna Müller", "name": "Anna Maria Müller"}
            )
        person = self.person(person_id)
        self.assertEqual(
            (person["first_name"], person["last_name"], person["name_needs_review"]), ("Anna Maria", "Müller", 1)
        )

    def test_legacy_name_only_patch_splits_the_new_name(self):
        person_id = self.create("Anna Müller")
        with patch.object(app, "notify_clusters_changed"), patch.object(app.person_suggestion_worker, "wake"):
            next_id = person_endpoints()["api_rename_person"](person_id, {"name": "Tom Schmidt"})["person_id"]
        person = self.person(next_id)
        self.assertEqual((person["first_name"], person["last_name"]), ("Tom", "Schmidt"))

    def test_persons_list_directory_and_preview(self):
        anna_m = self.create("Anna Müller")
        anna_s = self.create("Anna Schmidt")
        tom = self.create("Tom Becker")
        lea = self.create("Lea Marie Vogt")
        max_id = self.create("Max Paul Kern")
        persons = {person["id"]: person for person in person_endpoints()["api_persons"](Response())}
        self.assertEqual(persons[anna_m]["label"], "Anna M.")
        self.assertEqual((persons[tom]["name_needs_review"], persons[lea]["name_needs_review"]), (False, True))
        self.assertEqual(
            set(persons[lea]),
            {
                "id",
                "name",
                "first_name",
                "last_name",
                "nickname",
                "name_needs_review",
                "label",
            },
        )

        directory = person_endpoints()["api_person_directory"](search="an mü", limit=24, offset=0)
        self.assertEqual([item["id"] for item in directory["items"]], [anna_m])
        self.assertEqual(directory["items"][0]["label"], "Anna M.")
        self.assertEqual(
            [item["id"] for item in person_endpoints()["api_person_directory"](search="ller")["items"]], [anna_m]
        )
        review = person_endpoints()["api_person_directory"](limit=1, needs_review=True)
        self.assertEqual(
            (review["total"], review["has_more"], [item["id"] for item in review["items"]]), (2, True, [lea])
        )
        review = person_endpoints()["api_person_directory"](limit=1, offset=1, needs_review=True)
        self.assertEqual((review["has_more"], [item["id"] for item in review["items"]]), (False, [max_id]))
        self.assertEqual(person_endpoints()["api_person_profile"](anna_s)["label"], "Anna S.")

        preview = person_endpoints()["api_preview_person_name"](
            {"person_id": anna_s, "first_name": "Tom", "last_name": "Schmidt"}
        )
        self.assertEqual(preview["label"], "Tom S.")
        self.assertIsNone(preview["name_conflict"])
        self.assertEqual(
            sorted((item["id"], item["label_before"], item["label_after"]) for item in preview["affected"]),
            sorted([(anna_m, "Anna M.", "Anna"), (tom, "Tom", "Tom B.")]),
        )
        new = person_endpoints()["api_preview_person_name"](
            {"first_name": "Anna", "last_name": "Maier", "name": "anna müller"}
        )
        self.assertEqual(new["name_conflict"], {"id": anna_m, "name": "Anna Müller"})
        self.assertEqual(new["label"], "Anna Ma.")
        with self.assertRaises(HTTPException):
            person_endpoints()["api_preview_person_name"]({"person_id": 999})

    def test_shared_person_is_split(self):
        from backend.services import shared_sync_apply
        from backend.services.shared_sync_merge import Assignment

        with closing(schema.get_conn()) as conn, conn:
            shared_sync_apply._create_tables(conn)
            decision = Assignment("person", person_key="shared-1", person_name="Oma Gerda")
            person_id = shared_sync_apply._linked_person(conn, "scope", decision, {"shared-1": None})
        person = self.person(person_id)
        self.assertEqual(
            (person["first_name"], person["nickname"], person["name_needs_review"]), ("Gerda", "Oma Gerda", 1)
        )

    def test_name_form_setting(self):
        self.assertEqual(app.api_get_settings()["filename_person_name_form"], "full")
        with patch.object(app, "_preview_cache_settings", return_value={}):
            for value in ("bogus", None, 3):
                with self.subTest(value=value), self.assertRaises(HTTPException) as error:
                    app._update_library_settings({"filename_person_name_form": value})
                self.assertEqual(error.exception.status_code, 400)
            result = app._update_library_settings({"filename_person_name_form": "first"})
        self.assertEqual(
            (result["filename_person_name_form"], result["filename_person_name_form_default"]), ("first", "full")
        )
        self.assertEqual(storage.get_filename_person_name_form(), "first")
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE app_settings SET value = 'display' WHERE key = 'filename_person_name_form'")
        self.assertEqual(storage.get_filename_person_name_form(), "full")


if __name__ == "__main__":
    unittest.main()
