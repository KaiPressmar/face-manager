#!/usr/bin/env python3
"""Print aggregate statistics of a real Face Manager library as JSON.

Run this LOCALLY against your own library, then hand the output to
``scripts/scale-library.py --profile PROFILE.json`` so that the synthetic
library gets the same scale and distributions as yours.

    python scripts/library-profile.py /path/to/database.sqlite > profile.json

PRIVACY RULE (do not weaken it): the output contains only counts and
histograms. It must never contain names (people, albums, folders, files),
paths, embeddings, face/photo/cluster/person ids, dates, or coordinates. Every
value written below is a COUNT or a bucketed distribution of counts. When you
extend this script, keep it that way and review the JSON before sharing it.

The database is opened read-only through a ``file:...?mode=ro`` URI and no
application code is imported, so nothing in the library can change. If SQLite
cannot open a library that is currently in use, close Face Manager first or
point the script at a copy of the database file.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

PROFILE_VERSION = 1
ACTIVE = "active"
CLUSTER_BUCKETS = (("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4-10", 4, 10), ("11-100", 11, 100), (">100", 101, None))
SUBGROUP_BUCKETS = (
    ("1", 1, 1),
    ("2-5", 2, 5),
    ("6-20", 6, 20),
    ("21-100", 21, 100),
    ("101-500", 101, 500),
    (">500", 501, None),
)
PHOTO_FACE_BUCKETS = (("0", 0, 0), ("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4", 4, 4), ("5-8", 5, 8), (">8", 9, None))


def bucketed(values, buckets) -> dict[str, int]:
    """Count integer values per bucket; only the counts leave this function."""
    result = {label: 0 for label, _, _ in buckets}
    for value in values:
        for label, low, high in buckets:
            if value >= low and (high is None or value <= high):
                result[label] += 1
                break
    return result


def quantile(sorted_values, fraction):
    if not sorted_values:
        return 0
    return sorted_values[min(len(sorted_values) - 1, int(fraction * len(sorted_values)))]


def summary(values) -> dict[str, int]:
    ordered = sorted(values)
    return {
        "min": ordered[0] if ordered else 0,
        "median": quantile(ordered, 0.5),
        "p90": quantile(ordered, 0.9),
        "max": ordered[-1] if ordered else 0,
    }


def scalar(conn, sql, default=0):
    try:
        row = conn.execute(sql).fetchone()
    except sqlite3.OperationalError:  # an older library without this table or column
        return default
    return default if row is None or row[0] is None else row[0]


def column(conn, sql):
    try:
        return [row[0] for row in conn.execute(sql)]
    except sqlite3.OperationalError:
        return []


def profile(conn) -> dict:
    named_clusters_sql = "SELECT id FROM cluster WHERE person_id IS NOT NULL"
    faces = scalar(conn, "SELECT COUNT(*) FROM face")
    archived = {}
    try:
        for status, count in conn.execute(
            "SELECT review_status, COUNT(*) FROM face WHERE review_status != ? GROUP BY review_status", (ACTIVE,)
        ):
            archived[str(status)] = int(count)
    except sqlite3.OperationalError:
        pass
    named_faces = scalar(
        conn,
        f"""SELECT COUNT(*) FROM face WHERE review_status = '{ACTIVE}'
                                   AND cluster_id IN ({named_clusters_sql})""",
    )
    unnamed_active = scalar(
        conn,
        f"""SELECT COUNT(*) FROM face WHERE review_status = '{ACTIVE}'
                                      AND (cluster_id IS NULL OR cluster_id NOT IN ({named_clusters_sql}))""",
    )
    unnamed_sizes = column(
        conn,
        f"""
        SELECT COUNT(*) FROM face f JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = '{ACTIVE}' AND c.person_id IS NULL GROUP BY f.cluster_id""",
    )
    per_person_clusters = column(
        conn,
        """
        SELECT COUNT(*) FROM cluster c
        WHERE c.person_id IS NOT NULL AND EXISTS (SELECT 1 FROM face f WHERE f.cluster_id = c.id)
        GROUP BY c.person_id""",
    )
    per_person_faces = column(
        conn,
        f"""
        SELECT COUNT(*) FROM face f JOIN cluster c ON c.id = f.cluster_id
        WHERE c.person_id IS NOT NULL AND f.review_status = '{ACTIVE}' GROUP BY c.person_id""",
    )
    photos = scalar(conn, "SELECT COUNT(*) FROM image")
    faces_per_photo = column(
        conn, "SELECT COUNT(f.id) FROM image i LEFT JOIN face f ON f.image_id = i.id GROUP BY i.id"
    )
    # Locations of photos with a named face whose filename has not been renamed by Face Manager yet.
    # The application also requires the file to exist, so this is an estimate (usually a slight upper bound).
    rename_estimate = scalar(
        conn,
        f"""
        SELECT COUNT(*) FROM image_location l
        WHERE l.person_name_suffix IS NULL AND EXISTS (
            SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE f.image_id = l.image_id AND f.review_status = '{ACTIVE}' AND c.person_id IS NOT NULL)""",
    )
    return {
        "profile_version": PROFILE_VERSION,
        "counts": {
            "faces": faces,
            "named_faces": named_faces,
            "unnamed_active_faces": unnamed_active,
            "persons": scalar(conn, "SELECT COUNT(*) FROM person"),
            "clusters": scalar(conn, "SELECT COUNT(*) FROM cluster"),
            "named_clusters": sum(per_person_clusters),
            "unnamed_active_clusters": len(unnamed_sizes),
            "photos": photos,
            "photos_with_faces": sum(1 for count in faces_per_photo if count),
            "photo_locations": scalar(conn, "SELECT COUNT(*) FROM image_location"),
            "photos_with_gps": scalar(
                conn, "SELECT COUNT(*) FROM image WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
            ),
            "photos_with_capture_date": scalar(conn, "SELECT COUNT(*) FROM image WHERE captured_at IS NOT NULL"),
            "manual_faces": scalar(conn, "SELECT COUNT(*) FROM face WHERE is_manual = 1"),
            "rename_candidates_estimate": rename_estimate,
            "face_action_history_entries": scalar(conn, "SELECT COUNT(*) FROM face_action_history"),
            "person_rejections": scalar(conn, "SELECT COUNT(*) FROM face_person_rejection"),
            "pair_separations": scalar(conn, "SELECT COUNT(*) FROM face_pair_separation"),
        },
        "archived_faces_by_review_status": archived,
        "unnamed_cluster_size_histogram": bucketed(unnamed_sizes, CLUSTER_BUCKETS),
        "subgroups_per_person": {
            **summary(per_person_clusters),
            "histogram": bucketed(per_person_clusters, SUBGROUP_BUCKETS),
        },
        "named_faces_per_person": summary(per_person_faces),
        "faces_per_photo_histogram": bucketed(faces_per_photo, PHOTO_FACE_BUCKETS),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate, anonymous statistics of a Face Manager library.")
    parser.add_argument("database", type=Path, help="path to database.sqlite (opened read-only)")
    parser.add_argument("-o", "--output", type=Path, help="write the JSON here instead of stdout")
    args = parser.parse_args()
    if not args.database.is_file():
        print(f"No such database file: {args.database}", file=sys.stderr)
        return 2
    uri = f"file:{quote(str(args.database.resolve()))}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=30)
        result = profile(conn)
    except sqlite3.DatabaseError as error:
        print(f"Could not read the library read-only ({error}). Close Face Manager or use a copy.", file=sys.stderr)
        return 1
    finally:
        try:
            conn.close()
        except NameError:
            pass
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
