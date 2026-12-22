"""Cluster page bootstrap payload, encoded once per library state.

The overview lists every group, so in large libraries the query and the JSON
encoding dominate a page view. The encoded body is cached with the cluster,
person and image query-cache tags: any write that invalidates those tags, or
moves faces, groups or names (the library generation), produces a new body.
The ETag is derived from the body, so an unchanged overview answers 304.
The gzip form is built with the body, so compression is paid once per state.
"""

from __future__ import annotations

from contextlib import closing

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn
from .cache import app_cache
from .http_compress import EncodedBody, encode_json
from .inbox_placement import pending_placement_cluster_ids
from .storage import (
    QUERY_CACHE_TAG_CLUSTER_FACES,
    QUERY_CACHE_TAG_CLUSTERS,
    QUERY_CACHE_TAG_IMAGES,
    QUERY_CACHE_TAG_PERSONS,
    UNKNOWN_PERSON_LABEL,
    get_cluster_faces,
    get_cluster_summary,
    list_face_review_groups,
)

# Tag invalidation and the library generation decide freshness; the time limit
# only bounds memory for an idle page.
_OVERVIEW_TTL_SECONDS = 300.0


def placement_pending_cluster_ids() -> frozenset[int]:
    """Groups whose faces still wait for their automatic placement."""
    with closing(get_conn()) as conn:
        return frozenset(pending_placement_cluster_ids(conn))


def load_cluster_summaries(conn) -> list[dict]:
    """List active groups by size, then by name, as the cluster sidebar shows them.

    Counting through the (review_status, cluster_id) index avoids reading the
    face rows, which hold the embeddings.
    """
    rows = conn.execute(
        """
        WITH counts AS (
            SELECT cluster_id, COUNT(*) AS face_count, MIN(id) AS representative_face_id
            FROM face WHERE review_status = ? AND cluster_id IS NOT NULL
            GROUP BY cluster_id
        )
        SELECT c.id, c.label, p.name, counts.face_count, counts.representative_face_id
        FROM counts JOIN cluster c ON c.id = counts.cluster_id
        LEFT JOIN person p ON p.id = c.person_id
        ORDER BY
            counts.face_count DESC,
            CASE WHEN COALESCE(TRIM(p.name), '') = '' THEN 1 ELSE 0 END ASC,
            COALESCE(p.name, ?) COLLATE NOCASE ASC,
            c.id ASC
        """,
        (FACE_REVIEW_STATUS_ACTIVE, UNKNOWN_PERSON_LABEL),
    ).fetchall()
    return [
        {
            "cluster_id": cluster_id,
            "cluster_label": label,
            "person_name": name,
            "face_count": int(face_count),
            "representative_face_id": representative,
        }
        for cluster_id, label, name, face_count, representative in rows
    ]


def _library_generation(conn) -> int:
    row = conn.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()
    return row[0] if row else 0


def _summaries(pending: frozenset[int]) -> list[dict]:
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        clusters = load_cluster_summaries(conn)
    for cluster in clusters:
        if cluster["cluster_id"] in pending:
            cluster["placement_pending"] = True
    return clusters


def _overview(library_id: str, include_first_cluster: bool, pending: frozenset[int]) -> EncodedBody:
    clusters = _summaries(pending)
    first_cluster = None
    if include_first_cluster and clusters:
        first_cluster_id = clusters[0]["cluster_id"]
        summary = get_cluster_summary(first_cluster_id)
        if summary is not None:
            first_cluster = {**summary, "faces": get_cluster_faces(first_cluster_id)}
    return encode_json(
        {
            "clusters": clusters,
            "review_groups": list_face_review_groups(),
            "first_cluster": first_cluster,
            "assignment_library_id": library_id,
        }
    )


def _cached(key, build, tags) -> EncodedBody:
    with closing(get_conn()) as conn:
        generation = _library_generation(conn)
    pending = placement_pending_cluster_ids()
    return app_cache.get_or_set(
        (*key, generation, pending),
        lambda: build(pending),
        ttl_seconds=_OVERVIEW_TTL_SECONDS,
        tags=tags,
    )


_TAGS = frozenset({QUERY_CACHE_TAG_CLUSTERS, QUERY_CACHE_TAG_PERSONS, QUERY_CACHE_TAG_IMAGES})


def cluster_overview_json(library_id: str, *, include_first_cluster: bool = False) -> EncodedBody:
    """Return the ETag, body and gzip form of the encoded cluster-page bootstrap payload."""
    tags = _TAGS | {QUERY_CACHE_TAG_CLUSTER_FACES} if include_first_cluster else _TAGS
    return _cached(
        ("cluster_overview_json", library_id, include_first_cluster),
        lambda pending: _overview(library_id, include_first_cluster, pending),
        set(tags),
    )


def cluster_summaries_json() -> EncodedBody:
    """Return the ETag, body and gzip form of the encoded cluster sidebar list."""
    return _cached(("cluster_summaries_json",), lambda pending: encode_json(_summaries(pending)), set(_TAGS))
