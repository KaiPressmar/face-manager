"""Opt-in gzip helpers and the paged, compressed face-review-group faces route."""

import gzip
import json
import unittest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.api.face_review_groups import create_face_review_groups_router
from backend.services.http_compress import (
    GZIP_MIN_BYTES,
    accepts_gzip,
    encode_json,
    gzip_etag,
    json_response,
)


def _request(value=None):
    headers = [(b"accept-encoding", value.encode())] if value is not None else []
    return Request({"type": "http", "headers": headers})


class HttpCompressTest(unittest.TestCase):
    def test_accept_encoding_parsing(self):
        self.assertFalse(accepts_gzip(_request()))
        self.assertFalse(accepts_gzip(_request("identity")))
        self.assertTrue(accepts_gzip(_request("br, gzip;q=0.5")))
        self.assertFalse(accepts_gzip(_request("gzip;q=0, *")))
        self.assertTrue(accepts_gzip(_request("*")))

    def test_small_bodies_stay_identity(self):
        encoded = encode_json({"a": 1})
        self.assertIsNone(encoded.gzipped)
        response = json_response(_request("gzip"), encoded)
        self.assertNotIn("content-encoding", response.headers)
        self.assertEqual(response.headers["etag"], encoded.etag)

    def test_helper_variants_and_not_modified(self):
        encoded = encode_json({"items": ["x" * 20] * 200})
        self.assertGreater(len(encoded.body), GZIP_MIN_BYTES)
        self.assertEqual(gzip.decompress(encoded.gzipped), encoded.body)
        self.assertEqual(encode_json({"items": ["x" * 20] * 200}), encoded)

        plain = json_response(_request(), encoded)
        packed = json_response(_request("gzip"), encoded)
        self.assertEqual(plain.body, encoded.body)
        self.assertEqual(packed.body, encoded.gzipped)
        self.assertEqual(plain.headers["etag"], encoded.etag)
        self.assertEqual(packed.headers["etag"], gzip_etag(encoded.etag))
        self.assertEqual(packed.headers["content-encoding"], "gzip")
        for response in (plain, packed):
            self.assertEqual(response.headers["vary"], "Accept-Encoding")
        for tag in (encoded.etag, gzip_etag(encoded.etag), f"W/{encoded.etag}", f'"other", {encoded.etag}'):
            for accept in (None, "gzip"):
                response = json_response(
                    Request(
                        {
                            "type": "http",
                            "headers": [(b"if-none-match", tag.encode())]
                            + ([(b"accept-encoding", accept.encode())] if accept else []),
                        }
                    ),
                    encoded,
                )
                self.assertEqual((response.status_code, response.body), (304, b""))
                self.assertEqual(response.headers["vary"], "Accept-Encoding")


class FaceReviewGroupFacesTest(unittest.TestCase):
    def setUp(self):
        self.faces = [{"id": index, "image_id": index // 3, "person_name": "Zoë"} for index in range(1, 61)]
        app = FastAPI()

        def normalize(key):
            if key not in ("unknown_person", "unassigned"):
                raise ValueError("Unbekannte Gruppe")
            return key

        def faces_for(key):
            return {
                "group_key": key,
                "label": "L",
                "face_count": len(self.faces),
                "cluster_count": 60,
                "faces": list(self.faces),
            }

        app.include_router(
            create_face_review_groups_router(
                assignment_snapshot=lambda read: {**read(), "assignment_library_id": "lib"},
                get_faces_for_review_group=faces_for,
                normalize_face_review_group=normalize,
            )
        )
        self.client = TestClient(app)
        self.path = "/api/face-review-groups/unknown_person/faces"

    def test_default_response_is_unchanged(self):
        response = self.client.get(self.path, headers={"Accept-Encoding": "identity"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["vary"], "Accept-Encoding")
        self.assertNotIn("x-total-count", response.headers)
        self.assertEqual(
            response.content,
            json.dumps(
                {
                    "group_key": "unknown_person",
                    "label": "L",
                    "face_count": 60,
                    "cluster_count": 60,
                    "faces": self.faces,
                    "assignment_library_id": "lib",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode(),
        )

    def test_gzip_decodes_to_identity_body(self):
        plain = self.client.get(self.path, headers={"Accept-Encoding": "identity"})
        packed = self.client.get(self.path, headers={"Accept-Encoding": "gzip"})
        self.assertEqual(packed.headers["content-encoding"], "gzip")
        self.assertEqual(packed.content, plain.content)

    def test_paging_reports_total_and_keeps_group_counts(self):
        page = self.client.get(self.path, params={"limit": 25, "offset": 50})
        data = page.json()
        self.assertEqual([face["id"] for face in data["faces"]], list(range(51, 61)))
        self.assertEqual((data["total"], data["offset"], data["limit"], data["face_count"]), (60, 50, 25, 60))
        self.assertEqual(page.headers["x-total-count"], "60")
        self.assertEqual(self.client.get(self.path, params={"limit": 5}).json()["faces"], self.faces[:5])
        self.assertEqual(self.client.get(self.path, params={"offset": 58}).json()["faces"], self.faces[58:])
        self.assertEqual(self.client.get(self.path, params={"offset": 99}).json()["faces"], [])

    def test_invalid_input_is_rejected(self):
        self.assertEqual(self.client.get(self.path, params={"limit": 501}).status_code, 422)
        self.assertEqual(self.client.get(self.path, params={"limit": 0}).status_code, 422)
        self.assertEqual(self.client.get(self.path, params={"offset": -1}).status_code, 422)
        self.assertEqual(self.client.get("/api/face-review-groups/nope/faces").status_code, 400)


if __name__ == "__main__":
    unittest.main()
