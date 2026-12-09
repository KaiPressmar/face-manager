import ctypes
import errno
import hashlib
import hmac
import json
import logging
import math
import os
import sqlite3
import stat
import struct
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Sized
from contextlib import closing, contextmanager, nullcontext
from functools import lru_cache
from itertools import groupby, islice
from threading import Lock
from time import monotonic, sleep
from typing import List, Tuple
from uuid import uuid4

import numpy as np

from ..db.schema import (
    FACE_REVIEW_STATUS_ACTIVE,
    FACE_REVIEW_STATUS_NOT_FACE,
    FACE_REVIEW_STATUS_UNKNOWN_PERSON,
    VALID_FACE_REVIEW_STATUSES,
    calculate_file_hash,
    get_conn,
    normalize_person_name_key,
)
from ..error_logging import (
    DEFAULT_FILE_LOG_LEVEL,
    configure_error_logging,
    normalize_file_log_level,
)
from ..models.clustering import (
    FaceClustering,
    consolidate_small_clusters,
    order_embeddings_by_similarity,
    split_heterogeneous_clusters,
    tune_distance_threshold,
)
from .assignment_review_metadata import (
    assignment_metadata_available, clear_person_rejection, clear_unnamed_pair_separations,
    enforce_unnamed_pair_separations, preserve_metadata_during_regrouping, record_assignment_provenance,
    record_person_rejection, set_trusted_person,
)
from .cache import app_cache
from .capture_evidence import capture_evidence, distinct_capture_indexes, same_capture
from .desktop import is_windows_path, translate_windows_path
from .filesystem_paths import filesystem_path, stored_path
from .face_action_history import (
    face_action_watch_available, pause_face_action_watch, record_face_action, record_person_merge, record_person_rename,
)
from .face_geometry import face_boxes_overlap
from .filename_format import (
    DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR,
    DEFAULT_FILENAME_PERSON_JOINER,
    FILENAME_PERSON_NAME_FORMS,
    normalize_filename_person_name_form,
    build_person_filename_preview,
    filename_validation_error,
)
from .geo_query import GeoPhotoSelection, photo_selection_sql
from .person_names import (
    LABEL_BASES,
    compute_person_labels,
    given_name,
    search_key,
    sync_person_name_parts,
)
from .photo_identity import RegisteredPhotoChanged, database_file_identity, file_identity, open_registered_photo

_CAPTURE_FIELD_NAMES = ("content_hash", "visual_hash", "directory", "captured_at", "captured_at_utc", "capture_time_source")
_CAPTURE_FIELDS = ", ".join(f"i.{field}" for field in _CAPTURE_FIELD_NAMES)
_FACE_BOX_FIELDS = "f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h"

configure_error_logging()
logger = logging.getLogger("face_manager.storage")

DEFAULT_CLUSTER_DISTANCE_THRESHOLD = 0.5
DEFAULT_CLUSTER_STRICTNESS = 1.0 - DEFAULT_CLUSTER_DISTANCE_THRESHOLD
# Increment this only when existing faces need a different clustering pass.
CLUSTERING_RECIPE_VERSION = 1
_CLUSTERING_RECIPE_SETTING = "clustering_recipe"
DEFAULT_FILENAME_PERSON_SUFFIX_FORMAT = " {names}"
DEFAULT_PERSISTED_FILE_LOG_LEVEL = DEFAULT_FILE_LOG_LEVEL
DEFAULT_UI_THEME = "system"
VALID_UI_THEMES = ("system", "light", "dark")
DEFAULT_AUTOMATIC_UPDATE_CHECKS = True
UNKNOWN_PERSON_LABEL = "Unbekannt"
MAX_IMAGE_PAGE_SIZE = 200
MAX_PERSON_DIRECTORY_PAGE_SIZE = 100
SQLITE_SAFE_ID_BATCH_SIZE = 500
_RECLUSTER_FACE_IDS_TABLE = "face_manager_recluster_face_ids"
_RECLUSTER_PROTECTED_CLUSTER_IDS_TABLE = (
    "face_manager_recluster_protected_cluster_ids"
)
_RECLUSTER_TEMP_ID_TABLES = {
    _RECLUSTER_FACE_IDS_TABLE,
    _RECLUSTER_PROTECTED_CLUSTER_IDS_TABLE,
}
QUERY_CACHE_TTL_SECONDS = 5.0
QUERY_CACHE_TAG_IMAGES = "images"
QUERY_CACHE_TAG_FOLDERS = "folders"
QUERY_CACHE_TAG_PERSONS = "persons"
QUERY_CACHE_TAG_RENAMES = "renames"
QUERY_CACHE_TAG_CLUSTERS = "clusters"
QUERY_CACHE_TAG_SETTINGS = "settings"
QUERY_CACHE_TAG_PERSON_FACES = "person_faces"
QUERY_CACHE_TAG_CLUSTER_FACES = "cluster_faces"
REVIEW_GROUP_UNASSIGNED = "unassigned"
REVIEW_GROUP_UNKNOWN_PERSON = FACE_REVIEW_STATUS_UNKNOWN_PERSON
REVIEW_GROUP_NOT_FACE = FACE_REVIEW_STATUS_NOT_FACE
VALID_FACE_REVIEW_GROUPS = {
    REVIEW_GROUP_UNASSIGNED,
    REVIEW_GROUP_UNKNOWN_PERSON,
    REVIEW_GROUP_NOT_FACE,
}


def _id_batches(values: list[int], batch_size: int = SQLITE_SAFE_ID_BATCH_SIZE):
    """Yield bounded ID batches below every supported SQLite variable limit."""
    for start in range(0, len(values), batch_size):
        yield values[start : start + batch_size]


def _replace_recluster_temp_ids(cur, table_name: str, values) -> None:
    """Populate one internal temporary ID table without a giant SQL list."""
    if table_name not in _RECLUSTER_TEMP_ID_TABLES:
        raise ValueError("Unsupported reclustering temporary table")
    cur.execute(
        f"CREATE TEMP TABLE IF NOT EXISTS {table_name} "
        "(id INTEGER PRIMARY KEY) WITHOUT ROWID"
    )
    cur.execute(f"DELETE FROM {table_name}")
    cur.executemany(
        f"INSERT OR IGNORE INTO {table_name}(id) VALUES (?)",
        ((int(value),) for value in values),
    )


def _safe_float(v):
    """Convert SQLite numeric representations to a float.

    Args:
        v: Numeric value or little-endian float bytes.

    Returns:
        Converted floating-point value.

    Raises:
        TypeError: If the value uses an unsupported representation.
    """
    if isinstance(v, (float, int)):
        return float(v)
    if isinstance(v, bytes):
        import struct

        return struct.unpack("<d", v)[0]
    raise TypeError(f"Unexpected bbox type: {type(v)}")


def get_cluster_distance_threshold(*, conn=None) -> float:
    """Return the persisted clustering distance threshold."""
    if conn is not None:
        return _read_cluster_distance_threshold(conn)
    with closing(get_conn()) as conn:
        return _read_cluster_distance_threshold(conn)


@contextmanager
def library_settings_transaction(*, renames_changed: bool = False):
    """Commit one settings update and publish cache invalidations together."""
    with closing(get_conn()) as conn, conn:
        yield conn
    tags = (QUERY_CACHE_TAG_SETTINGS, QUERY_CACHE_TAG_RENAMES) if renames_changed else (QUERY_CACHE_TAG_SETTINGS,)
    invalidate_query_cache_tags(*tags)


def _write_app_settings(rows, *, conn=None, renames_changed: bool = False) -> None:
    sql = """INSERT INTO app_settings(key, value) VALUES(?, ?)
             ON CONFLICT(key) DO UPDATE SET value = excluded.value"""
    if conn is not None:
        conn.executemany(sql, rows)
    else:
        with library_settings_transaction(renames_changed=renames_changed) as connection:
            connection.executemany(sql, rows)


def _read_cluster_distance_threshold(conn) -> float:
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("cluster_distance_threshold",),
        ).fetchone()
    except sqlite3.OperationalError:
        return DEFAULT_CLUSTER_DISTANCE_THRESHOLD
    if not row:
        return DEFAULT_CLUSTER_DISTANCE_THRESHOLD
    try:
        return float(row["value"])
    except (TypeError, ValueError):
        return DEFAULT_CLUSTER_DISTANCE_THRESHOLD


def _clustering_recipe_state(cur) -> str:
    settings = dict(cur.execute(
        "SELECT key, value FROM app_settings WHERE key IN (?, ?)",
        (_CLUSTERING_RECIPE_SETTING, "applied_clustering_version"),
    ).fetchall())
    recipe, _, state = settings.get(_CLUSTERING_RECIPE_SETTING, "").partition(":")
    if recipe.isdecimal():
        epoch = int(recipe)
        if epoch > CLUSTERING_RECIPE_VERSION:
            return "current"
        if epoch == CLUSTERING_RECIPE_VERSION and state in {"current", "pending", "finalized"}:
            return state
    elif CLUSTERING_RECIPE_VERSION == 1:
        # Older installations recorded the software version only after a full pass.
        legacy = settings.get("applied_clustering_version", "").split(".")
        if len(legacy) == 3 and all(part.isdecimal() for part in legacy):
            if tuple(map(int, legacy)) >= (0, 25, 0):
                return "current"
    return "needed"


def get_clustering_recipe_state() -> str:
    """Return whether the library needs to start, resume or skip the recipe."""
    with closing(get_conn()) as conn:
        state = _clustering_recipe_state(conn.cursor())
    return "current" if state == "finalized" else state


def _write_clustering_recipe_state(conn, state: str) -> None:
    _write_app_settings([(_CLUSTERING_RECIPE_SETTING, f"{CLUSTERING_RECIPE_VERSION}:{state}")], conn=conn)


def prepare_clustering_recipe() -> None:
    """Persist the rebuild scope before a version migration starts changing groups."""
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if _clustering_recipe_state(cur) != "needed":
            return
        counts = _count_recluster_group_faces(cur, scoped=False)
        mark_persons_dirty_for_recluster(cur, counts, include_unassigned=None in counts)
        _write_clustering_recipe_state(conn, "pending" if counts else "finalized")


def complete_clustering_recipe() -> bool:
    """Mark a finalized recipe applied once all its active groups are committed."""
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        state = _clustering_recipe_state(cur)
        if state == "current":
            return True
        if state != "finalized":
            return False
        _write_clustering_recipe_state(conn, "current")
    return True


def get_last_seen_changelog_version() -> str | None:
    """Return the last release whose user-facing notes were dismissed."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("last_seen_changelog_version",),
        ).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()
    value = str(row["value"]).strip() if row and row["value"] is not None else ""
    return value or None


def set_last_seen_changelog_version(version: str) -> str:
    """Persist that the user dismissed one release's notes."""
    normalized = str(version).strip()
    if not normalized:
        raise ValueError("Missing changelog version")
    _write_app_settings([("last_seen_changelog_version", normalized)])
    return normalized


def get_automatic_update_checks() -> bool:
    """Return whether Face Manager may contact GitHub for update metadata."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("automatic_update_checks",),
        ).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()
    if not row:
        return DEFAULT_AUTOMATIC_UPDATE_CHECKS
    return str(row["value"]).strip().lower() not in {"0", "false", "no", "off"}


def set_automatic_update_checks(enabled: bool, *, conn=None) -> bool:
    """Persist the opt-out switch for automatic GitHub update checks."""
    if not isinstance(enabled, bool):
        raise ValueError("automatic_update_checks must be a boolean")
    _write_app_settings([("automatic_update_checks", "1" if enabled else "0")], conn=conn)
    return enabled


def get_skipped_update_version() -> str | None:
    """Return the release version the user chose not to see again."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("skipped_update_version",),
        ).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()
    value = str(row["value"]).strip() if row and row["value"] is not None else ""
    return value or None


def set_skipped_update_version(version: str | None) -> str | None:
    """Skip one release; a later version will still be offered automatically."""
    normalized = str(version or "").strip()
    conn = get_conn()
    if normalized:
        conn.execute(
            """
            INSERT INTO app_settings(key, value) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            ("skipped_update_version", normalized),
        )
    else:
        conn.execute(
            "DELETE FROM app_settings WHERE key = ?", ("skipped_update_version",)
        )
    conn.commit()
    conn.close()
    return normalized or None


def _derive_clustering_profile(distance_threshold: float) -> dict[str, float]:
    """Build safe, coherent defaults from the legacy global threshold."""
    neighbor = float(np.clip(distance_threshold, 0.0, 1.0))
    return {
        "neighbor_threshold": neighbor,
        "cohesion_threshold": neighbor,
        "person_anchor_threshold": float(min(0.48, neighbor * 0.70)),
        "ambiguity_margin": float(max(0.055, neighbor * 0.09)),
        "cluster_support_ratio": 0.80,
        "outlier_threshold": float(min(1.0, neighbor * 1.12)),
    }


def get_clustering_profile(conn=None) -> dict[str, float]:
    """Return the persisted multi-dimensional clustering profile.

    Older databases only contain ``cluster_distance_threshold`` and therefore
    transparently receive safe derived defaults until auto-tuning stores the
    individual profile values.
    """
    own_connection = conn is None
    if own_connection:
        threshold = get_cluster_distance_threshold()
        conn = get_conn()
    else:
        threshold = _read_cluster_distance_threshold(conn)
    profile = _derive_clustering_profile(threshold)
    try:
        rows = conn.execute(
            """
            SELECT key, value FROM app_settings
            WHERE key IN (
                'cluster_cohesion_threshold',
                'cluster_person_anchor_threshold',
                'cluster_ambiguity_margin',
                'cluster_support_ratio',
                'cluster_outlier_threshold'
            )
            """
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        if own_connection:
            conn.close()
    key_map = {
        "cluster_cohesion_threshold": "cohesion_threshold",
        "cluster_person_anchor_threshold": "person_anchor_threshold",
        "cluster_ambiguity_margin": "ambiguity_margin",
        "cluster_support_ratio": "cluster_support_ratio",
        "cluster_outlier_threshold": "outlier_threshold",
    }
    for row in rows:
        try:
            profile[key_map[row["key"]]] = float(row["value"])
        except (KeyError, TypeError, ValueError):
            continue
    profile["strictness"] = float(np.clip(1.0 - threshold, 0.0, 1.0))
    return profile


def _persist_clustering_profile(profile: dict[str, float], *, conn=None) -> dict[str, float]:
    """Persist all internal thresholds as one atomic profile update."""
    settings = {
        "cluster_distance_threshold": profile["neighbor_threshold"],
        "cluster_cohesion_threshold": profile["cohesion_threshold"],
        "cluster_person_anchor_threshold": profile["person_anchor_threshold"],
        "cluster_ambiguity_margin": profile["ambiguity_margin"],
        "cluster_support_ratio": profile["cluster_support_ratio"],
        "cluster_outlier_threshold": profile["outlier_threshold"],
    }
    _write_app_settings([(key, str(float(value))) for key, value in settings.items()], conn=conn)
    return get_clustering_profile(conn) if conn is not None else get_clustering_profile()

def get_filename_person_suffix_format() -> str:
    """Return the persisted filename suffix format used for person names."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("filename_person_suffix_format",),
        ).fetchone()
    if not row:
        return DEFAULT_FILENAME_PERSON_SUFFIX_FORMAT
    value = (row["value"] or "").strip()
    if not value or "{names}" not in value:
        return DEFAULT_FILENAME_PERSON_SUFFIX_FORMAT
    return value


def get_filename_person_joiner() -> str:
    """Return the separator used between multiple person names."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("filename_person_joiner",),
        ).fetchone()
    if not row:
        return DEFAULT_FILENAME_PERSON_JOINER
    return row["value"] if row["value"] is not None else DEFAULT_FILENAME_PERSON_JOINER


def get_filename_person_block_separator() -> str:
    """Return the separator between filename and appended person names."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("filename_person_block_separator",),
        ).fetchone()
    if not row:
        return DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR
    return (
        row["value"]
        if row["value"] is not None
        else DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR
    )


def get_filename_person_name_form() -> str:
    """Return which name form is written into filenames (full, first, nickname)."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("filename_person_name_form",),
        ).fetchone()
    return normalize_filename_person_name_form(row["value"] if row else None)


def get_file_log_level() -> str:
    """Return the persisted log level used for the local error file."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            ("file_log_level",),
        ).fetchone()
    if not row:
        return DEFAULT_PERSISTED_FILE_LOG_LEVEL
    try:
        return normalize_file_log_level(row["value"])
    except ValueError:
        return DEFAULT_PERSISTED_FILE_LOG_LEVEL


def normalize_ui_theme(value: str | None) -> str:
    """Return a valid UI theme, falling back to the system default."""
    if value is None:
        return DEFAULT_UI_THEME
    normalized = str(value).strip().lower()
    if normalized not in VALID_UI_THEMES:
        raise ValueError(
            f"Invalid UI theme: {value!r}. Expected one of {VALID_UI_THEMES}."
        )
    return normalized


def normalize_ui_accent(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and len(value) == 7 and value[0] == "#" and all(
        char in "0123456789abcdefABCDEF" for char in value[1:]
    ):
        return value.lower()
    raise ValueError("Die Akzentfarbe muss im Format #RRGGBB angegeben werden.")


def get_ui_appearance(*, conn=None) -> tuple[str, str | None]:
    """Read both appearance preferences from one library snapshot."""
    with (nullcontext(conn) if conn is not None else closing(get_conn())) as connection:
        values = dict(connection.execute(
            "SELECT key, value FROM app_settings WHERE key IN ('ui_theme', 'ui_accent_color')"
        ).fetchall())
    try:
        mode = normalize_ui_theme(values.get("ui_theme"))
    except ValueError:
        mode = DEFAULT_UI_THEME
    try:
        accent = normalize_ui_accent(values.get("ui_accent_color") or None)
    except ValueError:
        accent = None
    return mode, accent


def set_cluster_distance_threshold(value: float, *, conn=None) -> float:
    """Persist legacy threshold and reset dependent values coherently."""
    threshold = float(value)
    _persist_clustering_profile(_derive_clustering_profile(threshold), conn=conn)
    return threshold


def set_clustering_strictness(value: float, *, conn=None) -> dict[str, float]:
    """Map one user-facing strictness control to the complete safe profile."""
    strictness = float(np.clip(value, 0.0, 1.0))
    return _persist_clustering_profile(
        _derive_clustering_profile(1.0 - strictness), conn=conn
    )


def auto_tune_cluster_distance_threshold() -> dict:
    """Tune the threshold from faces in person-assigned clusters.

    The sample is capped and taken round-robin across people so tuning remains
    responsive and people with large photo collections do not crowd out those
    with only a few assigned faces.
    """
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT f.embedding, c.person_id, c.id AS cluster_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.embedding IS NOT NULL
          AND c.person_id IS NOT NULL
          AND f.review_status = ?
        ORDER BY c.person_id, f.id
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    stability_rows = conn.execute(
        """
        SELECT f.embedding, c.id AS cluster_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.embedding IS NOT NULL
          AND c.person_id IS NULL
          AND f.review_status = ?
        ORDER BY c.id, f.id
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    conn.close()

    by_person_cluster: dict[int, dict[int, list[np.ndarray]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in rows:
        embedding = np.frombuffer(row["embedding"], dtype=np.float32)
        if embedding.size != 512:
            logger.warning(
                "Skipping invalid %s-dimensional embedding during threshold tuning",
                embedding.size,
            )
            continue
        cluster_embeddings = by_person_cluster[int(row["person_id"])][
            int(row["cluster_id"])
        ]
        if len(cluster_embeddings) < 100:
            cluster_embeddings.append(embedding)

    by_person: dict[int, list[tuple[np.ndarray, int]]] = {}
    for person_id, clusters in by_person_cluster.items():
        person_sample = []
        for sample_index in range(100):
            for cluster_id in sorted(clusters):
                cluster_embeddings = clusters[cluster_id]
                if sample_index >= len(cluster_embeddings):
                    continue
                person_sample.append((cluster_embeddings[sample_index], cluster_id))
                if len(person_sample) >= 100:
                    break
            if len(person_sample) >= 100:
                break
        by_person[person_id] = person_sample

    sampled_embeddings: list[np.ndarray] = []
    sampled_person_ids: list[int] = []
    sampled_cluster_ids: list[int] = []
    for sample_index in range(100):
        for person_id, person_rows in by_person.items():
            if sample_index >= len(person_rows):
                continue
            embedding, cluster_id = person_rows[sample_index]
            sampled_embeddings.append(embedding)
            sampled_person_ids.append(person_id)
            sampled_cluster_ids.append(cluster_id)
            if len(sampled_embeddings) >= 4000:
                break
        if len(sampled_embeddings) >= 4000:
            break

    if not sampled_embeddings:
        raise ValueError(
            "No person-assigned faces with embeddings are available for auto-tuning."
        )

    result = tune_distance_threshold(
        np.vstack(sampled_embeddings),
        np.asarray(sampled_person_ids, dtype=np.int64),
        cluster_ids=np.asarray(sampled_cluster_ids, dtype=np.int64),
    )
    tuned_threshold = float(result["threshold"])
    normalized_samples = np.vstack(sampled_embeddings).astype(np.float32)
    normalized_samples /= (
        np.linalg.norm(normalized_samples, axis=1, keepdims=True) + 1e-12
    )
    sampled_people = np.asarray(sampled_person_ids, dtype=np.int64)
    sampled_clusters = np.asarray(sampled_cluster_ids, dtype=np.int64)

    robust_cluster_radii = []
    for cluster_id in np.unique(sampled_clusters):
        members = normalized_samples[sampled_clusters == cluster_id]
        if members.shape[0] < 3:
            continue
        centroid = np.mean(members, axis=0)
        centroid /= np.linalg.norm(centroid) + 1e-12
        robust_cluster_radii.append(
            float(np.quantile(1.0 - members @ centroid, 0.95))
        )
    cohesion_threshold = tuned_threshold
    if robust_cluster_radii:
        observed_cohesion = float(np.quantile(robust_cluster_radii, 0.75))
        cohesion_threshold = float(
            np.clip(
                observed_cohesion,
                tuned_threshold * 0.85,
                tuned_threshold,
            )
        )

    # Preserve already coherent unknown groups as unsupervised stability
    # anchors. Heterogeneous legacy clusters are excluded because their robust
    # radius is already above the tuned identity boundary.
    stability_clusters: defaultdict[int, list[np.ndarray]] = defaultdict(list)
    oversized_stability_clusters: set[int] = set()
    for row in stability_rows:
        cluster_id = int(row["cluster_id"])
        cluster_embeddings = stability_clusters[cluster_id]
        if len(cluster_embeddings) >= 1000:
            oversized_stability_clusters.add(cluster_id)
            continue
        embedding = np.frombuffer(row["embedding"], dtype=np.float32)
        if embedding.size == 512:
            cluster_embeddings.append(embedding)
    stable_unknown_radii = []
    for cluster_id, cluster_embeddings in stability_clusters.items():
        if cluster_id in oversized_stability_clusters:
            continue
        if len(cluster_embeddings) < 5:
            continue
        members = np.vstack(cluster_embeddings).astype(np.float32)
        members /= np.linalg.norm(members, axis=1, keepdims=True) + 1e-12
        centroid = np.mean(members, axis=0)
        centroid /= np.linalg.norm(centroid) + 1e-12
        radius = float(np.quantile(1.0 - members @ centroid, 0.95))
        if radius <= tuned_threshold:
            stable_unknown_radii.append(radius)
    if stable_unknown_radii:
        # Every current cluster that already fits the tuned identity boundary
        # is a stability constraint. This prevents auto-tuning from destroying
        # a known-good but visually diverse group merely because most assigned
        # person subclusters happen to be tighter.
        stability_floor = float(max(stable_unknown_radii))
        cohesion_threshold = float(
            np.clip(
                max(cohesion_threshold, stability_floor),
                tuned_threshold * 0.85,
                tuned_threshold,
            )
        )

    positive_distances = []
    negative_distances = []
    observed_margins = []
    for index, embedding in enumerate(normalized_samples):
        same_cluster = sampled_clusters == sampled_clusters[index]
        same_cluster[index] = False
        same_person = sampled_people == sampled_people[index]
        same_person[index] = False
        positive_mask = same_cluster if np.any(same_cluster) else same_person
        negative_mask = sampled_people != sampled_people[index]
        if not np.any(positive_mask) or not np.any(negative_mask):
            continue
        positive = float(np.min(1.0 - normalized_samples[positive_mask] @ embedding))
        negative = float(np.min(1.0 - normalized_samples[negative_mask] @ embedding))
        positive_distances.append(positive)
        negative_distances.append(negative)
        observed_margins.append(negative - positive)

    anchor_threshold = min(0.48, tuned_threshold * 0.70)
    ambiguity_margin = max(0.055, tuned_threshold * 0.09)
    if positive_distances and negative_distances:
        positive_coverage = float(np.quantile(positive_distances, 0.75))
        negative_safety = float(np.quantile(negative_distances, 0.01))
        ambiguity_margin = float(
            np.clip(np.quantile(observed_margins, 0.10) * 0.50, 0.055, 0.18)
        )
        anchor_threshold = float(
            np.clip(
                min(negative_safety - ambiguity_margin, tuned_threshold * 0.80),
                max(0.18, positive_coverage),
                0.48,
            )
        )

    persisted_profile = _persist_clustering_profile(
        {
            "neighbor_threshold": tuned_threshold,
            "cohesion_threshold": cohesion_threshold,
            "person_anchor_threshold": anchor_threshold,
            "ambiguity_margin": ambiguity_margin,
            "cluster_support_ratio": 0.80,
            "outlier_threshold": float(
                min(1.0, max(tuned_threshold, cohesion_threshold * 1.12))
            ),
        }
    )
    result["threshold"] = persisted_profile["neighbor_threshold"]
    result["strictness"] = persisted_profile["strictness"]
    result["profile"] = persisted_profile
    result["precision_priority"] = True
    result["stability_cluster_count"] = len(stable_unknown_radii)
    return result


def set_filename_person_suffix_format(value: str, *, conn=None) -> str:
    """Persist the filename suffix format used for detected person names."""
    suffix_format = (value or "").strip()
    if not suffix_format or "{names}" not in suffix_format:
        raise ValueError("Filename suffix format must contain the {names} placeholder.")
    _write_app_settings([("filename_person_suffix_format", suffix_format)], conn=conn, renames_changed=True)
    return suffix_format


def set_filename_person_joiner(value: str, *, conn=None) -> str:
    """Persist the separator used between person names."""
    joiner = value if value is not None else DEFAULT_FILENAME_PERSON_JOINER
    _write_app_settings([("filename_person_joiner", joiner)], conn=conn, renames_changed=True)
    return joiner


def set_filename_person_block_separator(value: str, *, conn=None) -> str:
    """Persist the separator between filename and appended person names."""
    separator = (
        value if value is not None else DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR
    )
    _write_app_settings([("filename_person_block_separator", separator)], conn=conn, renames_changed=True)
    return separator


def set_filename_person_name_form(value: object, *, conn=None) -> str:
    """Persist which name form is written into filenames."""
    if value not in FILENAME_PERSON_NAME_FORMS:
        raise ValueError("Wähle eine gültige Namensform für Dateinamen.")
    _write_app_settings([("filename_person_name_form", value)], conn=conn, renames_changed=True)
    return value


def set_file_log_level(value: str, *, conn=None) -> str:
    """Persist the log level used for the local rotating error log."""
    normalized = normalize_file_log_level(value)
    _write_app_settings([("file_log_level", normalized)], conn=conn)
    return normalized


def set_ui_theme(value: str, *, conn=None) -> str:
    """Persist the UI theme preference (system, light or dark)."""
    normalized = normalize_ui_theme(value)
    _write_app_settings([("ui_theme", normalized)], conn=conn)
    return normalized


def set_ui_accent(value: object, *, conn=None) -> str | None:
    """Persist a validated sRGB accent or the uncustomized palette."""
    accent = normalize_ui_accent(value)
    _write_app_settings([("ui_accent_color", accent or "")], conn=conn)
    return accent


def _rename_filename_limit(directory: str) -> int:
    if os.name == "nt":
        return 255
    try:
        return os.pathconf(directory, "PC_NAME_MAX")
    except (AttributeError, OSError, ValueError):
        return 255


def _face_row_to_dict(r):
    """Convert a face database row to an API dictionary.

    Args:
        r: Mapping containing face and image columns.

    Returns:
        JSON-compatible face representation.
    """
    payload = {
        "id": r["id"],
        "image_id": r["image_id"],
        "bbox_x": _safe_float(r["bbox_x"]),
        "bbox_y": _safe_float(r["bbox_y"]),
        "bbox_w": _safe_float(r["bbox_w"]),
        "bbox_h": _safe_float(r["bbox_h"]),
        "cluster_id": r["cluster_id"],
        "person_name": r["person_name"] if "person_name" in r.keys() else None,
        "review_status": (
            r["review_status"]
            if "review_status" in r.keys() and r["review_status"] in VALID_FACE_REVIEW_STATUSES
            else FACE_REVIEW_STATUS_ACTIVE
        ),
    }
    # image_path is only carried where a consumer needs it (e.g. person faces).
    # Cluster and review grids render by face id, so they omit it and skip the
    # image JOIN entirely.
    if "image_path" in r.keys():
        payload["image_path"] = r["image_path"]
    return payload


def normalize_face_review_status(review_status: str | None) -> str:
    """Normalize a persisted face review status."""
    normalized = (review_status or "").strip()
    if normalized not in VALID_FACE_REVIEW_STATUSES:
        raise ValueError(f"Invalid face review status: {review_status}")
    return normalized


def normalize_face_review_group(group_key: str | None) -> str:
    """Normalize a UI-facing face review group key."""
    normalized = (group_key or "").strip()
    if normalized not in VALID_FACE_REVIEW_GROUPS:
        raise ValueError(f"Invalid face review group: {group_key}")
    return normalized


def _normalize_face_ids(face_ids) -> list[int]:
    """Normalize a face selection to unique positive identifiers."""
    normalized = []
    seen = set()
    for value in face_ids or []:
        face_id = int(value)
        if face_id <= 0 or face_id in seen:
            continue
        seen.add(face_id)
        normalized.append(face_id)
    if not normalized:
        raise ValueError("No face_ids supplied")
    return normalized


def _delete_empty_clusters(cur) -> None:
    """Delete cluster rows that no longer reference any face."""
    cur.execute(
        """
        DELETE FROM cluster
        WHERE NOT EXISTS (
            SELECT 1 FROM face WHERE face.cluster_id = cluster.id
        )
        """
    )


def _resolve_person_id(cur, person_name: str) -> int:
    """Resolve or create one canonical person identifier."""
    normalized_person_name = (person_name or "").strip()
    if not normalized_person_name:
        raise ValueError("Missing person_name")
    normalized_name_key = normalize_person_name_key(normalized_person_name)
    matching_people = cur.execute(
        """
        SELECT id, name
        FROM person
        WHERE LOWER(TRIM(name)) = LOWER(?)
        ORDER BY
            CASE WHEN TRIM(name) = name THEN 0 ELSE 1 END,
            CASE WHEN TRIM(name) = ? THEN 0 ELSE 1 END,
            CASE WHEN name = ? THEN 0 ELSE 1 END,
            id ASC
        """,
        (normalized_person_name, normalized_person_name, normalized_person_name),
    ).fetchall()

    person_id = None
    duplicate_person_ids = []
    for row in matching_people:
        row_name = (row["name"] or "").strip()
        if row_name.casefold() != normalized_name_key:
            continue
        if person_id is None:
            person_id = row["id"]
        else:
            duplicate_person_ids.append(row["id"])

    if person_id is None:
        cur.execute(
            "INSERT INTO person(name) VALUES (?)",
            (normalized_person_name,),
        )
        person_id = cur.lastrowid
        sync_person_name_parts(cur, person_id)
        return person_id

    placeholders = ",".join("?" for _ in duplicate_person_ids)
    if duplicate_person_ids:
        cur.execute(
            f"""
            UPDATE cluster
            SET person_id = ?
            WHERE person_id IN ({placeholders})
            """,
            (person_id, *duplicate_person_ids),
        )
        cur.execute(
            f"DELETE FROM person WHERE id IN ({placeholders})",
            duplicate_person_ids,
        )
        logger.warning(
            "Merged duplicate person rows %s into canonical person %s during face assignment",
            duplicate_person_ids,
            person_id,
        )
    canonical_name = (matching_people[0]["name"] or "").strip()
    if canonical_name != matching_people[0]["name"]:
        cur.execute(
            "UPDATE person SET name = ? WHERE id = ?",
            (canonical_name, person_id),
        )
    sync_person_name_parts(cur, person_id)
    return person_id


def _create_cluster_for_faces(cur, face_ids: list[int], person_id: int | None = None) -> int:
    """Create a new dedicated cluster for a face selection."""
    cur.execute(
        "INSERT INTO cluster(label, person_id) VALUES (?, ?)",
        (None, person_id),
    )
    cluster_id = int(cur.lastrowid)
    _assign_faces_to_cluster(cur, face_ids, cluster_id)
    return cluster_id


def count_active_inbox_faces() -> int:
    """Count active faces that are still waiting in the inbox."""
    conn = get_conn()
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM face
            WHERE review_status = ?
              AND cluster_id IS NULL
            """,
            (FACE_REVIEW_STATUS_ACTIVE,),
        ).fetchone()
    finally:
        conn.close()
    return int(row["count"]) if row else 0


def count_unassigned_cluster_faces() -> int:
    """Count active faces that belong to clusters without a person assignment."""
    conn = get_conn()
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM face f
            LEFT JOIN cluster c ON c.id = f.cluster_id
            WHERE f.review_status = ?
              AND (
                f.cluster_id IS NULL
                OR c.person_id IS NULL
              )
            """,
            (FACE_REVIEW_STATUS_ACTIVE,),
        ).fetchone()
    finally:
        conn.close()
    return int(row["count"]) if row else 0


# Sentinel row in ``recluster_dirty_person`` for faces that belong to no person.
UNASSIGNED_DIRTY_SENTINEL = -1


def _ensure_recluster_dirty_table(cur) -> None:
    """Make the dirty-scope table available on any connection.

    ``init_db`` creates it normally; doing it idempotently here keeps the
    helpers self-sufficient for leaner schemas too.
    """
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS recluster_dirty_person (
            person_id INTEGER PRIMARY KEY
        )
        """
    )


def mark_persons_dirty_for_recluster(
    cur,
    person_ids=None,
    include_unassigned: bool = True,
) -> None:
    """Record which persons need their subclusters rebuilt.

    Written inside the same transaction as the assignment change so the scope
    can never drift from the data. Passing ``person_ids=None`` marks every
    person, which is the safe fallback for coarse changes.
    """
    targets: set[int] = set()
    if person_ids is None:
        targets.update(
            int(row["id"]) for row in cur.execute("SELECT id FROM person").fetchall()
        )
    else:
        targets.update(int(person_id) for person_id in person_ids if person_id is not None)
    if include_unassigned:
        targets.add(UNASSIGNED_DIRTY_SENTINEL)
    if not targets:
        return
    _ensure_recluster_dirty_table(cur)
    cur.executemany(
        "INSERT OR IGNORE INTO recluster_dirty_person(person_id) VALUES (?)",
        [(person_id,) for person_id in sorted(targets)],
    )


def mark_persons_dirty_for_faces(cur, face_ids, include_unassigned: bool = True) -> None:
    """Mark the persons currently owning the given faces as needing a rebuild."""
    normalized = [int(face_id) for face_id in face_ids or []]
    if not normalized:
        if include_unassigned:
            mark_persons_dirty_for_recluster(cur, [], include_unassigned=True)
        return
    placeholders = ",".join("?" for _ in normalized)
    rows = cur.execute(
        f"""
        SELECT DISTINCT c.person_id AS person_id
        FROM face f
        LEFT JOIN cluster c ON c.id = f.cluster_id
        WHERE f.id IN ({placeholders})
        """,
        normalized,
    ).fetchall()
    person_ids = [row["person_id"] for row in rows if row["person_id"] is not None]
    mark_persons_dirty_for_recluster(cur, person_ids, include_unassigned=include_unassigned)


def _persons_of_faces(cur, face_ids) -> list[int]:
    """Persons currently owning the given faces, captured before a mutation."""
    normalized = [int(face_id) for face_id in face_ids or []]
    if not normalized:
        return []
    rows = cur.execute(
        """
        SELECT DISTINCT c.person_id AS person_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.id IN (SELECT value FROM json_each(?)) AND c.person_id IS NOT NULL
        """,
        (json.dumps(normalized),),
    ).fetchall()
    return [int(row["person_id"]) for row in rows]


def _load_dirty_recluster_scope(cur) -> tuple[set[int], bool]:
    """Return the persons awaiting a rebuild and whether the pool is dirty."""
    _ensure_recluster_dirty_table(cur)
    rows = cur.execute("SELECT person_id FROM recluster_dirty_person").fetchall()
    person_ids = {int(row["person_id"]) for row in rows}
    include_unassigned = UNASSIGNED_DIRTY_SENTINEL in person_ids
    person_ids.discard(UNASSIGNED_DIRTY_SENTINEL)
    return person_ids, include_unassigned


def _clear_dirty_recluster_person(cur, person_id: int | None) -> None:
    """Drop one dirty marker after its group was rebuilt successfully."""
    _ensure_recluster_dirty_table(cur)
    cur.execute(
        "DELETE FROM recluster_dirty_person WHERE person_id = ?",
        (UNASSIGNED_DIRTY_SENTINEL if person_id is None else int(person_id),),
    )


def count_reclusterable_faces() -> int:
    """Count all active faces rebuilt by a full clustering pass."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS count FROM face WHERE review_status = ?",
            (FACE_REVIEW_STATUS_ACTIVE,),
        ).fetchone()
    finally:
        conn.close()
    return int(row["count"]) if row else 0


def count_scoped_reclusterable_faces() -> int:
    """Count only the faces the next scoped rebuild would actually touch.

    Used as the queue's work estimate so the progress bar reflects the real
    amount of work instead of the whole library.
    """
    with closing(get_conn()) as conn:
        return sum(_count_recluster_group_faces(conn.cursor(), scoped=True).values())


def _count_recluster_group_faces(cur, scoped: bool) -> dict[int | None, int]:
    dirty_group = ""
    parameters: tuple = (FACE_REVIEW_STATUS_ACTIVE,)
    if scoped:
        person_ids, include_unassigned = _load_dirty_recluster_scope(cur)
        if not person_ids and not include_unassigned:
            return {}
        dirty_group = """
            AND ((c.person_id IS NULL AND ?) OR c.person_id IN (
                SELECT p.id FROM person p JOIN recluster_dirty_person d ON d.person_id = p.id
            ))
        """
        parameters = (*parameters, include_unassigned)
    return dict(cur.execute(f"""
        SELECT c.person_id, COUNT(*) FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ? {dirty_group}
        GROUP BY c.person_id
    """, parameters).fetchall())


def _assign_faces_to_cluster(
    cur,
    face_ids: list[int],
    cluster_id: int,
    only_unclaimed: bool = False,
) -> int:
    """Attach one or more faces to an existing cluster.

    Args:
        only_unclaimed: Compare-and-set guard for background clustering passes.
            Between reading the candidate faces and writing the result, the
            expensive embedding work runs, during which the user may assign or
            archive one of those faces. With this guard the pass only claims
            faces that are *still* unassigned, so an interactive change always
            wins instead of being silently overwritten.

    Returns:
        Number of faces actually attached.
    """
    updated = 0
    guard = " AND cluster_id IS NULL AND review_status = ?" if only_unclaimed else ""
    for batch in _id_batches(face_ids):
        placeholders = ",".join("?" for _ in batch)
        params: list[object] = [cluster_id, FACE_REVIEW_STATUS_ACTIVE, *batch]
        if only_unclaimed:
            params.append(FACE_REVIEW_STATUS_ACTIVE)
        cur.execute(
            f"""
            UPDATE face
            SET cluster_id = ?, review_status = ?
            WHERE id IN ({placeholders}){guard}
            """,
            params,
        )
        updated += int(cur.rowcount or 0)
    return updated


def _move_faces_to_hidden_review_status(
    cur,
    face_ids: list[int],
    review_status: str,
) -> None:
    """Move faces into a hidden review queue while preserving useful grouping."""
    if not face_ids:
        return

    normalized_status = normalize_face_review_status(review_status)
    if normalized_status == FACE_REVIEW_STATUS_ACTIVE:
        raise ValueError("Hidden review status required")

    selected = json.dumps(face_ids)
    rows = cur.execute(
        """
        SELECT id, cluster_id
        FROM face
        WHERE id IN (SELECT value FROM json_each(?))
        ORDER BY id ASC
        """,
        (selected,),
    ).fetchall()

    selected_by_cluster: dict[int, list[int]] = {}
    unclustered_face_ids: list[int] = []
    for row in rows:
        cluster_id = row["cluster_id"]
        if cluster_id is None:
            unclustered_face_ids.append(int(row["id"]))
            continue
        selected_by_cluster.setdefault(int(cluster_id), []).append(int(row["id"]))

    for cluster_id, selected_cluster_face_ids in selected_by_cluster.items():
        source_cluster_face_count = int(
            cur.execute(
                "SELECT COUNT(*) AS count FROM face WHERE cluster_id = ?",
                (cluster_id,),
            ).fetchone()["count"]
        )
        if source_cluster_face_count == len(selected_cluster_face_ids):
            cur.execute(
                "UPDATE cluster SET person_id = NULL WHERE id = ?",
                (cluster_id,),
            )
            continue
        _create_cluster_for_faces(cur, selected_cluster_face_ids)

    if unclustered_face_ids:
        _create_cluster_for_faces(cur, unclustered_face_ids)

    cur.execute(
        """
        UPDATE face
        SET review_status = ?
        WHERE id IN (SELECT value FROM json_each(?))
        """,
        (normalized_status, selected),
    )


def _recluster_capture_projection(cur) -> tuple[str, str]:
    available_image_fields = {row["name"] for row in cur.execute("PRAGMA table_info(image)").fetchall()}
    capture_fields = [
        f"i.{field}" if field in available_image_fields else f"NULL AS {field}"
        for field in _CAPTURE_FIELD_NAMES
    ]
    capture_projection = ", ".join(capture_fields)
    image_join = "LEFT JOIN image i ON i.id = f.image_id" if available_image_fields else ""
    return capture_projection, image_join


def _load_recluster_target_rows(cur, projection, image_join, *, unclaimed_only=True):
    unclaimed = "AND f.cluster_id IS NULL" if unclaimed_only else ""
    return cur.execute(
        f"""
        SELECT f.id, f.embedding, f.image_id, {_FACE_BOX_FIELDS}, {projection}
        FROM face f
        JOIN {_RECLUSTER_FACE_IDS_TABLE} target ON target.id = f.id
        {image_join}
        WHERE f.review_status = ? {unclaimed}
        ORDER BY f.id ASC
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()


def _plan_fresh_inbox_clusters(target_rows, profile, progress_callback=None, stage_callback=None, check_cancelled=None):
    """Compute a fresh group partition without mutating SQLite."""
    from ..models.clustering import cluster_inbox_faces

    if stage_callback is not None:
        stage_callback("processing")
    def continue_loading() -> bool:
        if check_cancelled is not None:
            check_cancelled()
        return True

    target_with_embeddings, matrix = _valid_face_vectors(target_rows, continue_loading)
    face_ids = [row["id"] for row in target_with_embeddings]
    usable = set(face_ids)
    without_embeddings = [row["id"] for row in target_rows if row["id"] not in usable]
    labels = cluster_inbox_faces(
        matrix, profile["neighbor_threshold"], **_clustering_capture_context(target_with_embeddings),
        stable_ids=face_ids, cohesion_threshold=profile["cohesion_threshold"],
        outlier_threshold=profile["outlier_threshold"], progress_callback=progress_callback,
        stage_callback=stage_callback, check_cancelled=check_cancelled,
    ) if face_ids else []
    return face_ids, labels, without_embeddings


def _apply_inbox_partition(
    cur, normalized_face_ids, partition, *, enforce_separations, existing_cluster_ids=(),
    person_id=None, only_unclaimed=True,
) -> None:
    target_face_ids, target_logical_cluster_ids, faces_without_embeddings = partition
    resolved_cluster_ids: dict[int, int] = {}
    grouped_face_ids: defaultdict[int, list[int]] = defaultdict(list)
    existing_cluster_id_set = set(existing_cluster_ids)
    for face_id, logical_cluster_id in zip(
        target_face_ids,
        target_logical_cluster_ids,
    ):
        if logical_cluster_id in resolved_cluster_ids:
            cluster_id = resolved_cluster_ids[logical_cluster_id]
        elif logical_cluster_id in existing_cluster_id_set:
            cluster_id = logical_cluster_id
            resolved_cluster_ids[logical_cluster_id] = cluster_id
        else:
            cur.execute(
                "INSERT INTO cluster(label, person_id) VALUES (?, ?)",
                (None, person_id),
            )
            cluster_id = int(cur.lastrowid)
            resolved_cluster_ids[logical_cluster_id] = cluster_id

        grouped_face_ids[cluster_id].append(face_id)

    for face_id in faces_without_embeddings:
        cluster_id = _create_cluster_for_faces(cur, [face_id], person_id)
        grouped_face_ids[cluster_id].append(face_id)

    for cluster_id, grouped_ids in grouped_face_ids.items():
        _assign_faces_to_cluster(cur, grouped_ids, cluster_id, only_unclaimed=only_unclaimed)
    if enforce_separations:
        enforce_unnamed_pair_separations(cur, grouped_face_ids.keys(), movable_face_ids=normalized_face_ids)


def _recluster_active_faces_into_inbox(
    cur,
    face_ids: list[int],
    excluded_cluster_ids: set[int] | None = None,
    progress_callback=None,
    *,
    fresh: bool = False,
    enforce_separations: bool = True,
) -> int:
    """Cluster active faces only against the inbox and unassigned clusters.

    Faces already assigned to a person-owned cluster are intentionally excluded
    from the candidate pool so manual removals do not snap back into protected
    person clusters.
    """
    if not face_ids:
        return 0

    excluded_cluster_ids = excluded_cluster_ids or set()
    normalized_face_ids = sorted({int(face_id) for face_id in face_ids})
    _replace_recluster_temp_ids(
        cur,
        _RECLUSTER_FACE_IDS_TABLE,
        normalized_face_ids,
    )
    capture_projection, image_join = _recluster_capture_projection(cur)
    target_rows = _load_recluster_target_rows(cur, capture_projection, image_join)
    if not target_rows:
        return 0

    profile = get_clustering_profile()

    def report_clustering_progress(processed, _total):
        if progress_callback is not None and len(target_rows) > 1:
            progress_callback(min(processed, len(target_rows) - 1), len(target_rows))

    if fresh:
        partition = _plan_fresh_inbox_clusters(target_rows, profile, report_clustering_progress)
    else:
        candidate_rows = _load_recluster_candidates(cur, excluded_cluster_ids, capture_projection, image_join)
        partition, existing_cluster_ids = _plan_incremental_inbox_clusters(
            target_rows, candidate_rows, profile, report_clustering_progress,
        )

    _apply_inbox_partition(
        cur, normalized_face_ids, partition, enforce_separations=enforce_separations,
        existing_cluster_ids=() if fresh else existing_cluster_ids,
    )
    if progress_callback is not None:
        progress_callback(len(target_rows), len(target_rows))
    return len(target_rows)


def _load_recluster_candidates(cur, excluded_cluster_ids, capture_projection, image_join):
    candidate_params: list[object] = [FACE_REVIEW_STATUS_ACTIVE]
    candidate_exclusions = ""
    if excluded_cluster_ids:
        _replace_recluster_temp_ids(
            cur,
            _RECLUSTER_PROTECTED_CLUSTER_IDS_TABLE,
            excluded_cluster_ids,
        )
        candidate_exclusions = f"""
          AND NOT EXISTS (
              SELECT 1
              FROM {_RECLUSTER_PROTECTED_CLUSTER_IDS_TABLE} protected
              WHERE protected.id = f.cluster_id
          )
        """

    return cur.execute(
        f"""
        SELECT f.embedding, f.cluster_id, f.image_id, {_FACE_BOX_FIELDS}, {capture_projection}
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        {image_join}
        WHERE f.review_status = ?
          AND f.cluster_id IS NOT NULL
          AND c.person_id IS NULL
          {candidate_exclusions}
        ORDER BY f.id
        """,
        candidate_params,
    ).fetchall()


def _plan_incremental_inbox_clusters(target_rows, candidate_rows, profile, report_clustering_progress):
    threshold = profile["neighbor_threshold"]
    existing_rows, existing_matrix = _valid_face_vectors(candidate_rows)
    target_with_embeddings, target_matrix = _valid_face_vectors(target_rows)
    existing_cluster_ids = [row["cluster_id"] for row in existing_rows]
    target_face_ids = [row["id"] for row in target_with_embeddings]
    usable_ids = set(target_face_ids)
    faces_without_embeddings = [row["id"] for row in target_rows if row["id"] not in usable_ids]
    existing_context = _clustering_capture_context(existing_rows)
    target_context = _clustering_capture_context(target_with_embeddings)
    target_logical_cluster_ids = []

    if target_face_ids:
        clusterer = FaceClustering()
        if existing_cluster_ids:
            clusterer.load_existing(existing_matrix, np.asarray(existing_cluster_ids, dtype=int), **existing_context)
        target_logical_cluster_ids, _ = clusterer.add_and_assign(
            target_matrix, threshold, **target_context, progress_callback=report_clustering_progress,
        )
        combined_embeddings = np.vstack((existing_matrix, target_matrix))
        combined_cluster_ids = np.asarray(
            [*existing_cluster_ids, *target_logical_cluster_ids],
            dtype=int,
        )
        movable_mask = np.zeros(len(combined_embeddings), dtype=bool)
        movable_mask[len(existing_matrix):] = True
        combined_context = {key: existing_context[key] + target_context[key] for key in target_context}
        consolidated_ids = consolidate_small_clusters(
            combined_embeddings,
            combined_cluster_ids,
            threshold,
            movable_mask=movable_mask,
            **combined_context,
        )
        consolidated_ids = split_heterogeneous_clusters(
            combined_embeddings,
            consolidated_ids,
            profile["cohesion_threshold"],
            movable_mask=movable_mask,
            outlier_threshold=profile["outlier_threshold"],
            **combined_context,
        )
        target_logical_cluster_ids = [
            int(value) for value in consolidated_ids[len(existing_matrix):]
        ]

    return (target_face_ids, target_logical_cluster_ids, faces_without_embeddings), existing_cluster_ids


def normalize_folder_path(folder_path: str):
    """Trim and normalize a folder path.

    Args:
        folder_path: User-provided folder path.

    Returns:
        Platform-normalized folder path.
    """
    return os.path.normpath(folder_path.strip())


def _descendant_filter(folders):
    """Build SQL conditions selecting folders and descendants.

    Args:
        folders: Folder paths to include.

    Returns:
        SQL condition fragments and bound parameters.
    """
    conditions = []
    params = []
    for folder in dict.fromkeys(normalize_folder_path(path) for path in folders if path):
        # Escape the complete literal prefix, including its trailing separator.
        # On Windows a raw trailing ``\\`` would otherwise escape the SQL ``%``
        # wildcard itself, so only an exact (usually deepest) directory matched.
        separator = "\\" if "\\" in folder and "/" not in folder else os.sep
        trimmed_folder = folder.rstrip(separator)
        prefix = f"{trimmed_folder}{separator}"
        if separator == "/":
            # A binary prefix range respects case-sensitive POSIX paths and
            # keeps literal wildcard characters eligible for an index scan.
            upper = trimmed_folder + chr(ord(separator) + 1)
            conditions.append(
                "(location.directory COLLATE BINARY = ? OR "
                "(location.directory COLLATE BINARY >= ? AND location.directory COLLATE BINARY < ?))"
            )
            params.extend((folder, prefix, upper))
            continue
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(
            "(location.directory = ? OR location.directory LIKE ? ESCAPE '\\')"
        )
        params.extend((folder, f"{escaped}%"))
    return conditions, params


def invalidate_query_cache_tags(*tags: str) -> None:
    """Clear cached query groups by their logical data tags."""
    app_cache.invalidate_tags(*tags)


def invalidate_image_query_cache():
    """Clear cached image query results after image-related writes."""
    invalidate_query_cache_tags(
        QUERY_CACHE_TAG_IMAGES,
        QUERY_CACHE_TAG_FOLDERS,
        QUERY_CACHE_TAG_PERSONS,
        QUERY_CACHE_TAG_RENAMES,
        QUERY_CACHE_TAG_CLUSTERS,
        QUERY_CACHE_TAG_PERSON_FACES,
        QUERY_CACHE_TAG_CLUSTER_FACES,
    )


def _normalize_person_filters(persons):
    """Normalize person names for deterministic SQL filtering."""
    normalized = []
    seen = set()
    for person in persons or []:
        trimmed = (person or "").strip()
        if not trimmed:
            continue
        key = normalize_person_name_key(trimmed)
        if key in seen:
            continue
        seen.add(key)
        normalized.append(trimmed)
    return normalized


def get_image_detail_rows(image_id: int, *, include_archived: bool = False):
    """Load one image with its faces, shaped like the image page rows.

    Lets the review workspace open the full picture behind a face crop without
    paging through the library. The preferred location is picked the same way
    as in the paged query, so both views agree on the shown path.
    """
    conn = get_conn()
    try:
        return conn.execute(
            """
            WITH ranked_locations AS (
                SELECT
                    location.image_id,
                    location.path,
                    location.directory,
                    location.filename,
                    location.created_at,
                    ROW_NUMBER() OVER (
                        PARTITION BY location.image_id ORDER BY location.path
                    ) AS location_rank
                FROM image_location location
                WHERE location.image_id = ?
            )
            SELECT
                i.id AS image_id,
                COALESCE(location.path, i.path) AS image_path,
                COALESCE(location.directory, i.directory) AS directory,
                COALESCE(location.filename, i.filename) AS filename,
                location.created_at AS created_at,
                i.content_hash,
                i.raw_width, i.raw_height, i.exif_orientation,
                (
                    SELECT COUNT(*)
                    FROM image_location all_locations
                    WHERE all_locations.image_id = i.id
                ) AS location_count,
                f.id AS face_id,
                f.bbox_x,
                f.bbox_y,
                f.bbox_w,
                f.bbox_h,
                f.cluster_id,
                p.name AS person_name,
                f.review_status,
                f.is_manual,
                EXISTS (SELECT 1 FROM image_favorite fav WHERE fav.image_id = i.id) AS is_favorite
            FROM image i
            LEFT JOIN ranked_locations location
              ON location.image_id = i.id AND location.location_rank = 1
            LEFT JOIN face f ON f.image_id = i.id
              AND (? OR f.review_status = ?)
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE i.id = ?
            ORDER BY f.id
            """,
            (int(image_id), include_archived, FACE_REVIEW_STATUS_ACTIVE, int(image_id)),
        ).fetchall()
    finally:
        conn.close()


def normalize_face_status_filters(face_statuses):
    """Keep only the archived review statuses a caller may filter on.

    Tolerates non-sequence input because the API functions are also called
    directly in tests, where an unfilled query default is not a list.
    """
    if not isinstance(face_statuses, (list, tuple, set, frozenset)):
        return []
    allowed = {FACE_REVIEW_STATUS_UNKNOWN_PERSON, FACE_REVIEW_STATUS_NOT_FACE}
    return sorted({str(status) for status in face_statuses} & allowed)


def _photo_search_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _photo_search_path_keys(query: str) -> tuple[str, ...]:
    path_key = _photo_search_key(query.replace("\\", "/"))
    if not is_windows_path(query):
        return (path_key,)
    translated_path = translate_windows_path(query).replace("\\", "/")
    if query.endswith(("/", "\\")) and not translated_path.endswith("/"):
        translated_path += "/"
    return tuple(dict.fromkeys((path_key, _photo_search_key(translated_path))))


def _matching_images_cte(
    folders=None, persons=None, face_statuses=None, *, all_photos=False, selection=None,
    person_id=None, include_locations=False, import_job_id=None, search="", materialize_matches=False,
):
    """Select one matching image ID, with preferred location details when requested."""
    folders = folders or []
    persons = _normalize_person_filters(persons)
    face_statuses = normalize_face_status_filters(face_statuses)
    folder_conditions, params = _descendant_filter(folders)
    location_conditions = [f"({' OR '.join(folder_conditions)})"] if folder_conditions else []
    if search:
        # Match the same location that passes the folder filter. This also makes
        # the displayed filename for a deduplicated image the one that matched.
        path_keys = _photo_search_path_keys(search)
        path_matches = " OR ".join(
            "instr(photo_search_key(replace(location.path, char(92), '/')), ?) > 0" for _ in path_keys
        )
        location_conditions.append(f"(instr(photo_search_key(location.filename), ?) > 0 OR {path_matches})")
        params.extend((_photo_search_key(search), *path_keys))
    location_where = f"WHERE {' AND '.join(location_conditions)}" if location_conditions else ""
    selection_sql, selection_params = photo_selection_sql(selection) if selection is not None else ("1 = 1", [])
    import_join = ""
    import_params = []
    if import_job_id is not None:
        import_join = "JOIN import_photo ON import_photo.image_id = i.id AND import_photo.job_id = ?"
        import_params = [import_job_id]

    face_clause = ""
    face_params = []
    if not all_photos and not persons and not face_statuses and person_id is None:
        face_clause = """
        AND EXISTS (
            SELECT 1 FROM face f
            WHERE f.image_id = i.id AND f.review_status = ?
        )
        """
        face_params = [FACE_REVIEW_STATUS_ACTIVE]

    person_clause = ""
    person_params = []
    if persons:
        placeholders = ",".join("?" for _ in persons)
        person_clause = f"""
        AND i.id IN (
            SELECT f.image_id
            FROM face f
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE f.review_status = ?
              AND person_name_key(COALESCE(p.name, '{UNKNOWN_PERSON_LABEL}')) IN ({placeholders})
            GROUP BY f.image_id
            HAVING COUNT(DISTINCT person_name_key(COALESCE(p.name, '{UNKNOWN_PERSON_LABEL}'))) = ?
        )
        """
        person_params = [
            FACE_REVIEW_STATUS_ACTIVE,
            *[normalize_person_name_key(person) for person in persons],
            len(persons),
        ]

    status_clause = ""
    status_params = []
    if face_statuses:
        status_placeholders = ",".join("?" for _ in face_statuses)
        status_clause = f"""
        AND i.id IN (
            SELECT f.image_id
            FROM face f
            WHERE f.review_status IN ({status_placeholders})
        )
        """
        status_params = list(face_statuses)

    person_images = ""
    profile_params = []
    profile_location_join = ""
    if person_id is not None:
        person_images = """
        person_images AS (
            SELECT DISTINCT f.image_id
            FROM cluster c
            JOIN face f ON f.cluster_id = c.id AND f.review_status = ?
            WHERE c.person_id = ?
        ),
        """
        profile_params = [FACE_REVIEW_STATUS_ACTIVE, person_id]
        profile_location_join = "JOIN person_images ON person_images.image_id = location.image_id"

    if include_locations:
        # The selected path is unique. Fetch its columns only when building the page.
        location_columns = "location.image_id, MIN(location.path) AS path"
        location_group = "GROUP BY location.image_id"
        location_details = (
            ", location.path AS image_path, location.directory, location.filename, location.created_at"
        )
        location_join = """
        JOIN image_location location ON location.path = location_matches.path
                                    AND location.image_id = location_matches.image_id
        """
    else:
        location_columns = "DISTINCT location.image_id"
        location_group = location_details = location_join = ""

    matches_name = "matching_images"
    match_storage = ""
    matches_columns = location_details
    details_cte = ""
    if materialize_matches:
        # Share the filtered IDs and preferred paths between COUNT and paging.
        # The count does not need filenames, folders, or timestamps.
        matches_name = "matching_paths"
        match_storage = "MATERIALIZED "
        matches_columns = ", location_matches.path"
        location_join = ""
        details_cte = f"""
        , matching_images AS (
            SELECT matching_paths.image_id{location_details}
            FROM matching_paths
            JOIN image_location location ON location.path = matching_paths.path
                                        AND location.image_id = matching_paths.image_id
        )
        """
    sql = f"""
    WITH {person_images} location_matches AS (
        SELECT {location_columns}
        FROM image_location location
        {profile_location_join}
        {location_where}
        {location_group}
    ),
    {matches_name} AS {match_storage}(
        SELECT i.id AS image_id{matches_columns}
        FROM image i
        {import_join}
        JOIN location_matches ON location_matches.image_id = i.id
        {location_join}
        WHERE {selection_sql}
        {face_clause}
        {person_clause}
        {status_clause}
    )
    {details_cte}
    """
    return sql, [*profile_params, *params, *import_params, *selection_params, *face_params, *person_params, *status_params]


def _image_order_by(prefix: str, sort_by: str, sort_direction: str):
    """Return the ORDER BY clause for image pagination."""
    direction = "ASC" if sort_direction == "asc" else "DESC"
    if sort_by == "folder":
        return (
            f"{prefix}directory COLLATE NOCASE {direction}, "
            f"{prefix}filename COLLATE NOCASE ASC, "
            f"{prefix}image_path COLLATE NOCASE ASC, {prefix}image_id ASC"
        )
    return (
        f"{prefix}created_at IS NULL ASC, "
        f"{prefix}created_at {direction}, "
        f"{prefix}filename COLLATE NOCASE ASC, "
        f"{prefix}image_path COLLATE NOCASE ASC, {prefix}image_id ASC"
    )


def list_available_image_persons(folders=None, *, import_job_id=None):
    """List person names available within the current folder selection."""
    folders = folders or []
    cache_key = ("available_persons", tuple(folders))

    def load_people():
        cte, params = _matching_images_cte(folders=folders, import_job_id=import_job_id)
        conn = get_conn()
        rows = conn.execute(
            f"""
            {cte}
            SELECT DISTINCT COALESCE(p.name, '{UNKNOWN_PERSON_LABEL}') AS person_name
            FROM matching_images
            JOIN face f ON f.image_id = matching_images.image_id
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE f.review_status = ?
            ORDER BY person_name COLLATE NOCASE
            """,
            [*params, FACE_REVIEW_STATUS_ACTIVE],
        ).fetchall()
        conn.close()
        return [row["person_name"] for row in rows]

    if import_job_id is not None:
        return load_people()
    return app_cache.get_or_set(
        cache_key,
        load_people,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_IMAGES,
            QUERY_CACHE_TAG_PERSONS,
        },
    )


def list_images_page(
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    limit: int = 40,
    offset: int = 0,
    face_statuses=None,
    *,
    all_photos: bool = False,
    selection: GeoPhotoSelection | None = None,
    person_id: int | None = None,
    import_job_id: str | None = None,
    search: str | None = None,
):
    """List one page of images with clustered faces and preferred locations."""
    folders = folders or []
    persons = _normalize_person_filters(persons)
    face_statuses = normalize_face_status_filters(face_statuses)
    search = (search or "").strip()
    # Faces of a filtered-for status are shown too, so the user can see exactly
    # what made the image match.
    visible_statuses = [FACE_REVIEW_STATUS_ACTIVE, *face_statuses]
    sort_by = "folder" if sort_by == "folder" else "date"
    sort_direction = "asc" if sort_direction == "asc" else "desc"
    limit = max(1, min(int(limit), MAX_IMAGE_PAGE_SIZE))
    offset = max(0, int(offset))

    cache_key = (
        "image_page",
        tuple(folders),
        tuple(persons),
        tuple(face_statuses),
        sort_by,
        sort_direction,
        limit,
        offset,
        all_photos,
        person_id,
        search,
    )

    def load_page():
        filters = dict(
            folders=folders, persons=persons, face_statuses=face_statuses, all_photos=all_photos,
            selection=selection, person_id=person_id, import_job_id=import_job_id, search=search,
        )
        materialize_matches = bool(search) and sqlite3.sqlite_version_info >= (3, 35, 0)
        page_cte, page_params = _matching_images_cte(
            **filters, include_locations=True, materialize_matches=materialize_matches,
        )
        matching_order = _image_order_by("matching_images.", sort_by, sort_direction)
        paged_order = _image_order_by("paged_images.", sort_by, sort_direction)
        visible_placeholders = ",".join("?" for _ in visible_statuses)
        location_count = """
            (SELECT COUNT(*) FROM image_location all_locations WHERE all_locations.image_id = paged_images.image_id)
        """
        page_name = "paged_images"
        count_row = ""
        image_join = "JOIN"
        if materialize_matches:
            # The last row carries the total even when the requested page is empty.
            # Keep the existing SQLite row shape for real photos.
            page_name = "page_matches"
            count_row = """
                , paged_images AS (
                    SELECT image_id, image_path, directory, filename, created_at, NULL AS total FROM page_matches
                    UNION ALL
                    SELECT NULL, NULL, NULL, NULL, NULL, COUNT(*) FROM matching_paths
                )
            """
            location_count = f"COALESCE(paged_images.total, {location_count})"
            image_join = "LEFT JOIN"
            paged_order = f"paged_images.image_id IS NULL ASC, {paged_order}"
        page_sql = f"""
            {page_cte}, {page_name} AS (
                SELECT *
                FROM matching_images
                ORDER BY {matching_order}
                LIMIT ? OFFSET ?
            )
            {count_row}
            SELECT
                paged_images.image_id,
                paged_images.image_path,
                paged_images.directory,
                paged_images.filename,
                paged_images.created_at,
                i.content_hash,
                i.raw_width, i.raw_height, i.exif_orientation,
                {location_count} AS location_count,
                f.id AS face_id,
                f.bbox_x,
                f.bbox_y,
                f.bbox_w,
                f.bbox_h,
                f.cluster_id,
                p.name AS person_name,
                f.review_status,
                EXISTS (
                    SELECT 1 FROM image_favorite fav WHERE fav.image_id = paged_images.image_id
                ) AS is_favorite
            FROM paged_images
            {image_join} image i ON i.id = paged_images.image_id
            LEFT JOIN face f ON f.image_id = paged_images.image_id
                AND f.review_status IN ({visible_placeholders})
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            ORDER BY {paged_order}, f.id
        """
        with closing(get_conn()) as conn:
            if search:
                conn.create_function("photo_search_key", 1, _photo_search_key, deterministic=True)
            conn.execute("BEGIN")
            if not materialize_matches:
                count_cte, count_params = _matching_images_cte(**filters)
                total = conn.execute(
                    f"{count_cte} SELECT COUNT(*) AS total FROM matching_images", count_params,
                ).fetchone()["total"]
            rows = conn.execute(page_sql, [*page_params, limit, offset, *visible_statuses]).fetchall()
            if materialize_matches:
                total = rows.pop()["location_count"]
        return rows, total

    # Metadata backfill can change a geographic selection between requests.
    if selection is not None or import_job_id is not None:
        return load_page()
    return app_cache.get_or_set(
        cache_key,
        load_page,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_IMAGES,
            QUERY_CACHE_TAG_PERSONS,
        },
    )


def list_images(folders=None):
    """List images with clustered faces and preferred locations.

    Args:
        folders: Optional folder roots used to filter results.

    Returns:
        SQLite rows containing image, face, cluster, and person data.
    """
    folders = folders or []
    conditions, params = _descendant_filter(folders)
    where = ["f.review_status = ?"]
    location_where = f"WHERE {' OR '.join(conditions)}" if conditions else ""

    conn = get_conn()
    rows = conn.execute(
        f"""
        WITH ranked_locations AS (
            SELECT
                location.image_id,
                location.path,
                location.directory,
                location.filename,
                ROW_NUMBER() OVER (
                    PARTITION BY location.image_id ORDER BY location.path
                ) AS location_rank
            FROM image_location location
            {location_where}
        )
        SELECT
            i.id AS image_id,
            location.path AS image_path,
            location.directory,
            location.filename,
            i.content_hash,
            i.raw_width, i.raw_height, i.exif_orientation,
            (
                SELECT COUNT(*) FROM image_location all_locations
                WHERE all_locations.image_id = i.id
            ) AS location_count,
            f.id AS face_id,
            f.bbox_x,
            f.bbox_y,
            f.bbox_w,
            f.bbox_h,
            f.cluster_id,
            p.name AS person_name,
            f.review_status
        FROM image i
        JOIN ranked_locations location
            ON location.image_id = i.id AND location.location_rank = 1
        JOIN face f ON f.image_id = i.id
        LEFT JOIN cluster c ON f.cluster_id = c.id
        LEFT JOIN person p ON c.person_id = p.id
        WHERE {' AND '.join(where)}
        ORDER BY location.path, f.id
        """,
        [*params, FACE_REVIEW_STATUS_ACTIVE],
    ).fetchall()
    conn.close()
    return rows


def list_image_locations(image_ids, *, include_source_hash=False):
    """List every assigned location for canonical images.

    Args:
        image_ids: Canonical image identifiers to load.

    Returns:
        Mapping from image ID to ordered location dictionaries.
    """
    unique_ids = list(dict.fromkeys(image_ids))
    if not unique_ids:
        return {}

    placeholders = ",".join("?" for _ in unique_ids)
    conn = get_conn()
    rows = conn.execute(
        f"""
        SELECT image_id, path, directory, filename, content_hash
        FROM image_location
        WHERE image_id IN ({placeholders})
        ORDER BY image_id, path
        """,
        unique_ids,
    ).fetchall()
    conn.close()

    locations = defaultdict(list)
    for row in rows:
        locations[row["image_id"]].append(
            {
                "path": row["path"],
                "directory": row["directory"],
                "filename": row["filename"],
            }
        )
        if include_source_hash and row["content_hash"]:
            locations[row["image_id"]][-1]["source_hash"] = row["content_hash"]
    return dict(locations)


def build_folder_tree():
    """Build the imported folder hierarchy with unique image counts.

    Returns:
        Tree roots and aggregate image and folder counts.
    """
    def load_tree():
        conn = get_conn()
        rows = conn.execute(
            """
            SELECT location.image_id, location.directory
            FROM image_location location
            JOIN image i ON i.id = location.image_id
            WHERE i.processed_at IS NOT NULL
            ORDER BY location.directory
            """
        ).fetchall()
        conn.close()

        direct_images = defaultdict(set)
        all_image_ids = set()
        for row in rows:
            direct_images[row["directory"]].add(row["image_id"])
            all_image_ids.add(row["image_id"])

        nodes = {}

        def ensure_node(path):
            """Create a folder node and any missing ancestors."""
            if path in nodes:
                return nodes[path]
            parent = os.path.dirname(path) if path != os.path.dirname(path) else None
            node = {
                "path": path,
                "name": os.path.basename(path) or path,
                "direct_image_count": len(direct_images.get(path, set())),
                "image_count": 0,
                "children": [],
                "_parent": parent,
            }
            nodes[path] = node
            if parent is not None:
                ensure_node(parent)
            return node

        for directory in direct_images:
            ensure_node(directory)

        totals = defaultdict(set)
        for directory, image_ids in direct_images.items():
            current = directory
            while True:
                totals[current].update(image_ids)
                parent = os.path.dirname(current)
                if parent == current:
                    break
                current = parent

        roots = []
        for path, node in nodes.items():
            node["image_count"] = len(totals[path])
            parent = node.pop("_parent")
            if parent is None or parent not in nodes:
                roots.append(node)
            else:
                nodes[parent]["children"].append(node)

        def sort_nodes(items):
            """Sort folder nodes recursively by display name."""
            items.sort(key=lambda item: item["name"].casefold())
            for item in items:
                sort_nodes(item["children"])

        sort_nodes(roots)
        return {
            "roots": roots,
            "image_count": len(all_image_ids),
            "folder_count": len(nodes),
        }

    return app_cache.get_or_set(
        ("folder_tree",),
        load_tree,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_FOLDERS,
            QUERY_CACHE_TAG_IMAGES,
        },
    )


def get_image_preview_source(image_id: int):
    """Return the registered image identity without consulting the source filesystem."""
    conn = get_conn()
    try:
        return conn.execute(
            """SELECT id AS image_id, content_hash, exif_orientation, raw_width, raw_height
               FROM image WHERE id = ?""", (image_id,),
        ).fetchone()
    finally:
        conn.close()


def get_face_preview_source(face_id: int):
    """Return the registered image identity and raw face rectangle for a crop."""
    conn = get_conn()
    try:
        return conn.execute(
            """
            SELECT f.image_id, i.content_hash, i.exif_orientation, i.raw_width, i.raw_height,
                   f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h
            FROM face f JOIN image i ON i.id = f.image_id
            WHERE f.id = ?
            """,
            (face_id,),
        ).fetchone()
    finally:
        conn.close()


class ManualFaceConflictError(ValueError):
    """A photo or an existing face conflicts with a new manual mark."""


def _recorded_face_boxes(conn, image_id: int, *, include_not_faces: bool):
    boxes = []
    for row in conn.execute(
        "SELECT bbox_x, bbox_y, bbox_w, bbox_h, review_status FROM face WHERE image_id = ? ORDER BY id",
        (image_id,),
    ):
        if not include_not_faces and row["review_status"] == FACE_REVIEW_STATUS_NOT_FACE:
            continue
        try:
            box = tuple(_safe_float(row[key]) for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
        except (TypeError, ValueError, OverflowError, struct.error):
            continue
        if all(map(math.isfinite, box)) and min(box[2:]) > 0:
            boxes.append(box)
    return boxes


def get_recorded_face_boxes(image_id: int):
    """Return the raw rectangles used to suppress repeat detection suggestions."""
    with closing(get_conn()) as conn:
        return _recorded_face_boxes(conn, image_id, include_not_faces=True)


def create_manual_face(
    image_id: int,
    content_hash: str | None,
    geometry: tuple[int, int, int],
    box: tuple[int, int, int, int],
    person_name: str,
    *,
    source_path: str | None = None,
) -> tuple[int, int]:
    """Persist a named face and its registered raw coordinate system atomically."""
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        image = cur.execute(
            "SELECT content_hash, exif_orientation, raw_width, raw_height FROM image WHERE id = ?",
            (image_id,),
        ).fetchone()
        if image is None:
            raise LookupError("Das Bild wurde nicht gefunden.")
        if image["content_hash"] != content_hash or (source_path is not None and cur.execute(
            "SELECT 1 FROM image_location WHERE image_id = ? AND path = ?", (image_id, source_path),
        ).fetchone() is None):
            raise ManualFaceConflictError("Das Bild wurde geändert. Bitte lade es erneut.")

        registered = tuple(image[key] for key in ("exif_orientation", "raw_width", "raw_height"))
        if all(type(value) is int for value in registered) and registered[0] in range(1, 9) and min(registered[1:]) > 0:
            if registered != geometry:
                raise ManualFaceConflictError("Die Bildausrichtung wurde geändert. Bitte lade das Bild erneut.")
        else:
            cur.execute(
                "UPDATE image SET exif_orientation = ?, raw_width = ?, raw_height = ? WHERE id = ?",
                (*geometry, image_id),
            )

        if any(face_boxes_overlap(box, other) for other in _recorded_face_boxes(conn, image_id, include_not_faces=False)):
            raise ManualFaceConflictError("Dort ist bereits ein Gesicht markiert. Wähle einen anderen Bereich oder prüfe die vorhandene Markierung.")

        person_id = _resolve_person_id(cur, person_name)
        cur.execute(
            """INSERT INTO face(image_id, bbox_x, bbox_y, bbox_w, bbox_h, review_status, is_manual)
               VALUES (?, ?, ?, ?, ?, ?, 1)""",
            (image_id, *box, FACE_REVIEW_STATUS_ACTIVE),
        )
        face_id = int(cur.lastrowid)
        cluster_id = _create_cluster_for_faces(cur, [face_id], person_id=person_id)
        record_assignment_provenance(cur, [face_id], "manual")

    invalidate_image_query_cache()
    return face_id, cluster_id


def save_missing_image_geometry(image_id: int, content_hash: str, geometry: tuple[int, int, int]) -> None:
    """Publish geometry only to the registered content from which it was read."""
    conn = get_conn()
    try:
        # Geometry can be rediscovered. A busy import writer takes priority.
        conn.execute("PRAGMA busy_timeout = 0")
        result = conn.execute(
            """
            UPDATE image SET exif_orientation = ?, raw_width = ?, raw_height = ?
            WHERE id = ? AND content_hash = ?
              AND (exif_orientation IS NULL OR exif_orientation NOT BETWEEN 1 AND 8
                   OR raw_width IS NULL OR raw_width <= 0 OR raw_height IS NULL OR raw_height <= 0)
            """,
            (*geometry, image_id, content_hash),
        )
        conn.commit()
        if result.rowcount:
            invalidate_image_query_cache()
    finally:
        conn.close()


def open_available_image_file(
    image_id: int,
    preferred_path=None,
    *,
    require_preferred: bool = False,
    on_unavailable=None,
):
    """Open a verified source, preserving a selected location when required.

    Args:
        image_id: Canonical image identifier.
        preferred_path: Optional location to try first.
        require_preferred: Do not silently fall back when a specific UI path
            was selected by the user.

    Returns:
        Path, open source, and stat, or ``None`` if all locations are missing.
    """
    preferred_only = bool(require_preferred and preferred_path)
    with closing(get_conn()) as conn:
        rows = conn.execute(
            f"""
            SELECT location.path, COALESCE(location.content_hash, image.content_hash),
                   location.file_device, location.file_inode, location.file_size,
                   location.modified_at_ns, location.file_changed_at_ns
            FROM image_location location JOIN image ON image.id = location.image_id
            WHERE location.image_id = ?
            {"AND location.path = ?" if preferred_only else ""}
            ORDER BY CASE WHEN location.path = ? THEN 0 ELSE 1 END, location.path
            """,
            (image_id, preferred_path, preferred_path) if preferred_only else (image_id, preferred_path),
        ).fetchall()
    changed = None
    for path, content_hash, *identity in rows:
        try:
            source, info = open_registered_photo(path, content_hash, tuple(identity))
        except RegisteredPhotoChanged as error:
            changed = error
        except OSError as error:
            if on_unavailable is not None:
                on_unavailable(path, error)
            continue
        else:
            return path, source, info
    if changed is not None:
        raise changed
    return None


def get_available_image_path(image_id: int, preferred_path=None, *, require_preferred: bool = False):
    """Resolve a verified location without handing its open file to the caller."""
    available = open_available_image_file(image_id, preferred_path, require_preferred=require_preferred)
    if available is None:
        return None
    path, source, _ = available
    source.close()
    return path


class PendingImageRenameError(ValueError):
    """Deleting the image would detach an unfinished filesystem operation."""


def delete_image(image_id: int):
    """Delete an image and clean up empty clusters.

    Args:
        image_id: Canonical image identifier.

    Returns:
        Whether an image row was deleted.
    """
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if cur.execute("SELECT 1 FROM image_rename_intent WHERE image_id = ? LIMIT 1", (image_id,)).fetchone():
            raise PendingImageRenameError("Für dieses Foto ist eine Umbenennung offen. Prüfe zuerst die Speicherorte unter „Dateinamen“.")
        cur.execute("DELETE FROM image WHERE id = ?", (image_id,))
        deleted = cur.rowcount > 0
        if deleted:
            cur.execute(
                """
                DELETE FROM cluster
                WHERE NOT EXISTS (
                    SELECT 1 FROM face WHERE face.cluster_id = cluster.id
                )
                """
            )
    if deleted:
        invalidate_image_query_cache()
    return deleted


def list_faces_by_folder(folder_path: str):
    """List clustered faces below a folder.

    Args:
        folder_path: Folder root used to filter images.

    Returns:
        Face dictionaries for matching images.
    """
    rows = list_images([folder_path])
    return [
        _face_row_to_dict(
            {
                "id": row["face_id"],
                "image_id": row["image_id"],
                "image_path": row["image_path"],
                "bbox_x": row["bbox_x"],
                "bbox_y": row["bbox_y"],
                "bbox_w": row["bbox_w"],
                "bbox_h": row["bbox_h"],
                "cluster_id": row["cluster_id"],
                "person_name": row["person_name"],
                "review_status": FACE_REVIEW_STATUS_ACTIVE,
            }
        )
        for row in rows
    ]


def list_cluster_summaries():
    """List compact cluster summaries for the cluster sidebar."""
    def load_clusters():
        conn = get_conn()
        rows = conn.execute(
            """
            SELECT
                c.id AS cluster_id,
                c.label AS cluster_label,
                p.name AS person_name,
                COUNT(f.id) AS face_count,
                MIN(f.id) AS representative_face_id
            FROM cluster c
            JOIN face f ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE f.review_status = ?
            GROUP BY c.id, p.name
            ORDER BY
                face_count DESC,
                CASE WHEN COALESCE(TRIM(p.name), '') = '' THEN 1 ELSE 0 END ASC,
                COALESCE(p.name, ?) COLLATE NOCASE ASC,
                c.id ASC
            """,
            (FACE_REVIEW_STATUS_ACTIVE, UNKNOWN_PERSON_LABEL),
        ).fetchall()
        conn.close()
        return [
            {
                "cluster_id": r["cluster_id"],
                "cluster_label": r["cluster_label"],
                "person_name": r["person_name"],
                "face_count": int(r["face_count"]),
                "representative_face_id": r["representative_face_id"],
            }
            for r in rows
        ]

    return app_cache.get_or_set(
        ("cluster_summaries",),
        load_clusters,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_CLUSTERS,
            QUERY_CACHE_TAG_PERSONS,
            QUERY_CACHE_TAG_IMAGES,
        },
    )


def get_cluster_overview():
    """Bundle the cluster-page bootstrap data into a single response.

    Returns the sidebar summaries, review-queue counts, and the faces of the
    first (largest) cluster in one payload so the initial page load needs only
    one round trip instead of fetching the list and then the first cluster's
    faces sequentially. Each part reuses its own query cache.
    """
    clusters = list_cluster_summaries()
    review_groups = list_face_review_groups()
    first_cluster = None
    if clusters:
        first_cluster_id = clusters[0]["cluster_id"]
        summary = get_cluster_summary(first_cluster_id)
        if summary is not None:
            first_cluster = {**summary, "faces": get_cluster_faces(first_cluster_id)}
    return {
        "clusters": clusters,
        "review_groups": review_groups,
        "first_cluster": first_cluster,
    }


def get_cluster_summary(cluster_id: int):
    """Load compact metadata for one cluster."""
    return app_cache.get_or_set(
        ("cluster_summary", int(cluster_id)),
        lambda: _load_cluster_summary(cluster_id),
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_CLUSTERS,
            QUERY_CACHE_TAG_PERSONS,
            QUERY_CACHE_TAG_IMAGES,
        },
    )


def _load_cluster_summary(cluster_id: int):
    """Query compact metadata for one cluster from the database."""
    conn = get_conn()
    row = conn.execute(
        """
        SELECT
            c.id AS cluster_id,
            c.label AS cluster_label,
            p.name AS person_name,
            COUNT(f.id) AS face_count,
            MIN(f.id) AS representative_face_id
        FROM cluster c
        JOIN face f ON f.cluster_id = c.id
        LEFT JOIN person p ON c.person_id = p.id
        WHERE c.id = ?
          AND f.review_status = ?
        GROUP BY c.id, p.name
        """,
        (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchone()
    conn.close()
    if row is None:
        return None
    return {
        "cluster_id": row["cluster_id"],
        "cluster_label": row["cluster_label"],
        "person_name": row["person_name"],
        "face_count": int(row["face_count"]),
        "representative_face_id": row["representative_face_id"],
    }


def get_cluster_faces(cluster_id: int):
    """List faces assigned to a cluster.

    Args:
        cluster_id: Cluster identifier.

    Returns:
        Face dictionaries belonging to the cluster.
    """
    return app_cache.get_or_set(
        ("cluster_faces", int(cluster_id)),
        lambda: _load_cluster_faces(cluster_id),
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_CLUSTER_FACES,
            QUERY_CACHE_TAG_CLUSTERS,
            QUERY_CACHE_TAG_IMAGES,
        },
    )


def _load_cluster_faces(cluster_id: int):
    """Load faces for one cluster from the database."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT
            f.id, f.image_id,
            f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.cluster_id,
            p.name AS person_name, f.review_status, f.embedding
        FROM face f
        LEFT JOIN cluster c ON c.id = f.cluster_id
        LEFT JOIN person p ON p.id = c.person_id
        WHERE f.cluster_id = ?
          AND f.review_status = ?
        """,
        (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchall()
    conn.close()
    valid_rows = []
    valid_embeddings = []
    invalid_rows = []
    for row in rows:
        embedding_blob = row["embedding"]
        if embedding_blob is None:
            invalid_rows.append(row)
            continue
        embedding = np.frombuffer(embedding_blob, dtype=np.float32)
        if embedding.size != 512:
            invalid_rows.append(row)
            continue
        valid_rows.append(row)
        valid_embeddings.append(embedding)

    if len(valid_rows) > 1:
        similarity_order = order_embeddings_by_similarity(
            np.vstack(valid_embeddings),
            np.asarray([int(row["id"]) for row in valid_rows], dtype=np.int64),
        )
        ordered_rows = [valid_rows[int(index)] for index in similarity_order]
    else:
        ordered_rows = valid_rows
    ordered_rows.extend(sorted(invalid_rows, key=lambda row: int(row["id"])))
    return [_face_row_to_dict(row) for row in ordered_rows]


def load_all_embeddings() -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Load persisted embeddings with cluster and optional person identifiers.

    Returns:
        Embedding matrix, aligned cluster IDs, and person IDs. Unassigned
        clusters use ``-1`` as their person identifier.
    """
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT f.embedding, f.cluster_id, c.person_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.embedding IS NOT NULL
          AND f.cluster_id IS NOT NULL
          AND f.review_status = ?
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    conn.close()

    if not rows:
        return (
            np.empty((0, 512), dtype=np.float32),
            np.empty((0,), dtype=int),
            np.empty((0,), dtype=int),
        )

    embs: List[np.ndarray] = []
    cids: List[int] = []
    pids: List[int] = []
    for r in rows:
        if r["embedding"] is None:
            continue
        embs.append(np.frombuffer(r["embedding"], dtype=np.float32))
        cids.append(int(r["cluster_id"]))
        pids.append(int(r["person_id"]) if r["person_id"] is not None else -1)

    return (
        np.vstack(embs),
        np.array(cids, dtype=int),
        np.array(pids, dtype=int),
    )


_person_suggestion_epoch_lock = Lock()
_person_suggestion_epoch = uuid4().hex
_PERSON_SUGGESTION_PREVIEW_LIMIT = 6
_PERSON_SUGGESTION_REVIEW_FACE_LIMIT = 1024


def _person_suggestion_generation(cur):
    return cur.execute(
        """SELECT state.generation, state.processed_generation,
                  state.generation > state.processed_generation AS pending,
                  state.generation IN (state.processed_generation, appended.generation) AS unchanged_references,
                  state.generation > state.processed_generation
                    AND state.generation = reviewed.generation
                    AND state.processed_generation = reviewed.processed_generation AS continuing_review
           FROM person_suggestion_state state
           JOIN person_suggestion_append_state appended USING (id)
           JOIN person_suggestion_review_state reviewed USING (id)
           WHERE state.id = 1"""
    ).fetchone()


class StalePersonSuggestionError(ValueError):
    """A proposal changed after it was shown to the user."""

    def __init__(self, message="Mindestens ein Personenvorschlag hat sich geändert. Prüfe die aktualisierte Liste."):
        super().__init__(message)


class PersonSuggestionPhotoConflict(StalePersonSuggestionError):
    def __init__(self, conflicts: set[tuple[int, ...]]):
        super().__init__(
            "Die betroffenen Gesichtsausschnitte widersprechen einer Zuordnung auf demselben Foto oder einer Kopie davon. "
            "Prüfe die Ausschnitte oder ändere die Auswahl."
        )
        self.conflicts = sorted(conflicts)


class PersonSuggestionBusyError(RuntimeError):
    """The background publisher currently owns the proposal snapshot."""


@contextmanager
def _interactive_person_suggestion_lock():
    if not _person_suggestion_epoch_lock.acquire(timeout=.15):
        raise PersonSuggestionBusyError()
    try:
        yield
    finally:
        _person_suggestion_epoch_lock.release()


def invalidate_person_suggestion_epoch() -> None:
    """Invalidate issued tokens and in-flight work before replacing a library."""
    global _person_suggestion_epoch
    with _person_suggestion_epoch_lock:
        _person_suggestion_epoch = uuid4().hex


def get_person_suggestion_epoch() -> str:
    """Return the active library epoch for other snapshot-aware endpoints."""
    with _person_suggestion_epoch_lock:
        return _person_suggestion_epoch


@contextmanager
def person_suggestion_epoch_guard():
    """Hold the library epoch stable before acquiring a SQLite writer slot."""
    with _person_suggestion_epoch_lock:
        yield _person_suggestion_epoch


def is_person_suggestion_epoch_current(proposal_token: str) -> bool:
    """Check the library part of a token without asserting proposal validity."""
    if not isinstance(proposal_token, str):
        return False
    epoch, _, snapshot = proposal_token.partition(".")
    with _person_suggestion_epoch_lock:
        return bool(snapshot) and epoch == _person_suggestion_epoch


def _valid_face_vectors(rows, can_continue=None):
    usable_rows = []
    capacity = len(rows) if isinstance(rows, Sized) else 0
    matrix = np.empty((capacity, 512), dtype=np.float32)
    for index, row in enumerate(rows):
        if can_continue is not None and index % 512 == 0 and not can_continue():
            return None
        blob = row["embedding"]
        if not isinstance(blob, bytes) or len(blob) != 512 * 4:
            continue
        embedding = np.frombuffer(blob, dtype=np.float32)
        norm = np.linalg.norm(embedding)
        if not np.isfinite(norm) or norm <= 1e-12:
            continue
        size = len(usable_rows)
        if size == capacity:
            capacity = max(512, 2 * capacity)
            expanded = np.empty((capacity, 512), dtype=np.float32)
            expanded[:size] = matrix
            matrix = expanded
        np.divide(embedding, norm, out=matrix[size])
        usable_rows.append(row)
    return usable_rows, matrix[:len(usable_rows)]


def _proposal_box(row):
    box = tuple(row[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
    return box if all(isinstance(value, (int, float)) and math.isfinite(value) for value in box) and min(box[2:]) > 0 else None


def _same_photo_keys(row):
    """Use only exact photo identity when comparing crop coordinates."""
    return [(field, row[field]) for field in ("image_id", "content_hash", "visual_hash") if row[field]]


def _named_photo_conflict(person_id, other_person, other_trusted, overlap):
    return (other_person == person_id and not overlap
            or overlap and other_trusted == other_person != person_id)


def _clustering_capture_context(rows):
    boxes = [_proposal_box(row) for row in rows]
    return {
        "capture_ids": [capture_evidence(row) for row in rows],
        "photo_ids": [row["image_id"] if box is not None else None for row, box in zip(rows, boxes)],
        "boxes": boxes,
    }


def _proposal_appearance_centers(vectors, captures, trusted):
    center = FaceClustering._select_prototypes(vectors, max_prototypes=1)[0]
    centers = [vectors[int(np.argmax(vectors @ center))]]
    nearest = vectors @ centers[0]
    # Keep substantial or confirmed modes even when a legacy cluster mixes
    # appearances. Isolated, unconfirmed outliers do not become new anchors.
    secondary = np.argsort(nearest, kind="stable")
    candidates = dict.fromkeys([*secondary[trusted[secondary]], *secondary[:24]])
    for index in candidates:
        if len(centers) == 3:
            break
        if nearest[index] >= 0.68:
            continue
        close = vectors @ vectors[index]
        supporting = [captures[position] for position in np.flatnonzero(close >= 0.78)]
        if not trusted[index] and len(list(islice(distinct_capture_indexes(supporting), 2))) < 2:
            continue
        centers.append(vectors[index])
        nearest = np.maximum(nearest, close)
    return np.vstack(centers)


def _load_person_proposal_references(conn, can_continue):
    modes = defaultdict(list)
    examples = defaultdict(dict)
    photo_boxes = defaultdict(list)
    with_metadata = assignment_metadata_available(conn)
    trust_field = "m.trusted_person_id" if with_metadata else "NULL"
    metadata_join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if with_metadata else ""
    rejection_field = """EXISTS(SELECT 1 FROM face_person_rejection r
                                WHERE r.face_id = f.id AND r.person_id = c.person_id)""" if with_metadata else "0"
    rows = conn.execute(
        f"""SELECT f.id, f.image_id, f.embedding, f.cluster_id, c.person_id, {trust_field} AS trusted_person_id,
                   {rejection_field} AS rejects_label, {_CAPTURE_FIELDS}, {_FACE_BOX_FIELDS}
           FROM face f JOIN cluster c ON c.id = f.cluster_id
           JOIN image i ON i.id = f.image_id
           {metadata_join}
           WHERE f.review_status = ? AND c.person_id IS NOT NULL
           ORDER BY c.person_id, f.cluster_id, f.id""",
        (FACE_REVIEW_STATUS_ACTIVE,),
    )

    for (person_id, _), group in groupby(rows, lambda row: (row["person_id"], row["cluster_id"])):
        group = list(group)
        for row in group:
            box = _proposal_box(row)
            if box is not None:
                for key in _same_photo_keys(row):
                    photo_boxes[key].append((person_id, row["trusted_person_id"], box))
        prepared = _valid_face_vectors([row for row in group if not row["rejects_label"]], can_continue)
        if prepared is None:
            return None
        valid, vectors = prepared
        if not valid:
            continue
        captures = [capture_evidence(row) for row in valid]
        trusted = np.asarray([row["trusted_person_id"] == person_id for row in valid])
        ranked_positions = sorted(range(len(valid)), key=lambda index: not trusted[index])
        unique_positions = [ranked_positions[index] for index in distinct_capture_indexes(
            [captures[index] for index in ranked_positions],
        )]
        centers = _proposal_appearance_centers(
            vectors[unique_positions], [captures[index] for index in unique_positions], trusted[unique_positions],
        )
        appearances = np.argmax(vectors @ centers.T, axis=1)
        for mode, center in enumerate(centers):
            positions = np.flatnonzero(appearances == mode)
            if not len(positions):
                continue
            trusted_positions = positions[trusted[positions]]
            evidence = trusted_positions if len(trusted_positions) else positions
            representative = int(evidence[np.argmax(vectors[evidence] @ center)])
            center = vectors[representative]
            modes[person_id].append(center.copy())
            ranked = sorted(positions, key=lambda index: (not trusted[index], -float(vectors[index] @ center)))
            selected = distinct_capture_indexes([captures[index] for index in ranked])
            for capture_index in islice(selected, 3):
                position = ranked[capture_index]
                examples[person_id][valid[position]["id"]] = (captures[position], vectors[position].copy(), trusted[position])
    return {person_id: np.vstack(groups) for person_id, groups in modes.items()}, examples, photo_boxes


def _best_proposal_matches(vectors, prototypes, can_continue):
    """Keep only each face's two best identities, using bounded score matrices."""
    best = np.full(len(vectors), np.inf, dtype=np.float32)
    second = best.copy()
    winners = np.zeros(len(vectors), dtype=np.int64)
    for person_id, modes in prototypes.items():
        distances = np.full(len(vectors), np.inf, dtype=np.float32)
        for start in range(0, len(vectors), 512):
            if not can_continue():
                return None
            part = vectors[start : start + 512]
            nearest = distances[start : start + len(part)]
            for offset in range(0, len(modes), 64):
                local = 1.0 - np.max(part @ modes[offset : offset + 64].T, axis=1)
                np.minimum(nearest, local, out=nearest)
        better = distances < best
        second = np.where(better, best, np.minimum(second, distances))
        np.minimum(best, distances, out=best)
        winners[better] = person_id
    return winners, best, second


def _reference_face_ids(examples, supported_vectors, *, hint_captures=None, limit=2):
    center = np.mean(supported_vectors, axis=0)
    nearby = (
        face_id for face_id, (capture, vector, _) in examples.items()
        if hint_captures is None or (
            np.all(supported_vectors @ vector >= 1 - 0.22)
            and not any(same_capture(capture, target) for target in hint_captures)
        )
    )
    ranked = sorted(nearby, key=lambda face_id: (
        -float(examples[face_id][1] @ center) - 0.02 * examples[face_id][2], face_id,
    ))
    return [ranked[index] for index in islice(
        distinct_capture_indexes([examples[face_id][0] for face_id in ranked]), limit,
    )]


def _score_person_proposal_groups(rows, prototypes, can_continue):
    pending = []
    pending_count = 0

    def score():
        matrix = np.vstack([vectors for _, _, _, vectors in pending])
        matches = _best_proposal_matches(matrix, prototypes, can_continue)
        if matches is None:
            yield None
            return
        start = 0
        for cluster_id, group_size, valid, vectors in pending:
            stop = start + len(vectors)
            yield cluster_id, group_size, valid, vectors, tuple(values[start:stop] for values in matches)
            start = stop

    for cluster_id, group in groupby(rows, lambda row: row["cluster_id"]):
        group_rows = list(group)
        prepared = _valid_face_vectors(group_rows, can_continue)
        if prepared is None:
            yield None
            return
        valid, vectors = prepared
        if not valid:
            continue
        pending.append((cluster_id, len(group_rows), valid, vectors))
        pending_count += len(vectors)
        if pending_count >= 512:
            yield from score()
            pending.clear()
            pending_count = 0
    if pending:
        yield from score()


def _proposal_rejections(conn):
    rejected = set()
    rejected_crops = defaultdict(list)
    if assignment_metadata_available(conn):
        for row in conn.execute(f"""
            SELECT r.face_id, r.person_id, f.image_id, i.content_hash, i.visual_hash, {_FACE_BOX_FIELDS}
            FROM face_person_rejection r JOIN face f ON f.id = r.face_id JOIN image i ON i.id = f.image_id
        """):
            rejected.add((row["face_id"], row["person_id"]))
            box = _proposal_box(row)
            if box is not None:
                for key in _same_photo_keys(row):
                    rejected_crops[row["person_id"], key].append(box)
    return rejected, rejected_crops


def _collect_person_proposals(conn, can_continue):
    """Score one proposal per original group without changing any assignment."""
    references = _load_person_proposal_references(conn, can_continue)
    if references is None:
        return None
    prototypes, examples, named_photo_boxes = references
    if not prototypes:
        return []
    profile = get_clustering_profile(conn)
    anchor_limit = profile["person_anchor_threshold"]
    required_margin = profile["ambiguity_margin"]
    rejected, rejected_crops = _proposal_rejections(conn)
    rows = conn.execute(
        f"""SELECT f.id, f.image_id, f.embedding, f.cluster_id, {_CAPTURE_FIELDS}, {_FACE_BOX_FIELDS}
           FROM face f JOIN cluster c ON c.id = f.cluster_id
           JOIN image i ON i.id = f.image_id
           WHERE f.review_status = ? AND c.person_id IS NULL
           ORDER BY f.cluster_id, f.id""",
        (FACE_REVIEW_STATUS_ACTIVE,),
    )
    proposals = []
    for group in _score_person_proposal_groups(rows, prototypes, can_continue):
        if group is None or not can_continue():
            return None
        cluster_id, group_size, valid, vectors, matches = group
        face_ids = [row["id"] for row in valid]
        captures = [capture_evidence(row) for row in valid]
        winners, distances, runner_distances = matches
        if len(prototypes) > 1:
            margins = runner_distances - distances
            anchor = (distances <= anchor_limit) & (margins >= required_margin)
        else:
            margins = np.zeros(len(vectors), dtype=np.float32)
            anchor = distances <= min(anchor_limit, 0.34)
        if rejected:
            anchor &= np.asarray([(face_id, int(winner)) not in rejected for face_id, winner in zip(face_ids, winners)])
        group_photo_boxes = defaultdict(list)
        for index in sorted(np.flatnonzero(anchor), key=lambda position: (distances[position], face_ids[position])):
            row = valid[index]
            box = _proposal_box(row)
            if box is None:
                continue
            winner = int(winners[index])
            keys = _same_photo_keys(row)
            if any(
                _named_photo_conflict(winner, other_person, other_trusted, face_boxes_overlap(box, other_box))
                for key in keys for other_person, other_trusted, other_box in named_photo_boxes.get(key, ())
            ) or any(
                not face_boxes_overlap(box, other_box)
                for key in keys for other_box in group_photo_boxes[winner, key]
            ) or any(
                face_boxes_overlap(box, other_box)
                for key in keys for other_box in rejected_crops.get((winner, key), ())
            ):
                anchor[index] = False
                continue
            for key in keys:
                group_photo_boxes[winner, key].append(box)

        qualified = []
        for person_id in np.unique(winners[anchor]):
            positions = np.flatnonzero(anchor & (winners == person_id))
            independent = sum(1 for _ in distinct_capture_indexes([captures[index] for index in positions]))
            if independent >= 3:
                qualified.append((-independent, -len(positions), int(person_id)))
        if qualified:
            negative_capture_count, _, winner = min(qualified)
            kind, independent_captures = "group", -negative_capture_count
        else:
            # With less evidence, show only a detail-only hint for one or two crops
            # that agree strongly, backed by two independent reference captures.
            winner = int(winners[0])
            strong = (distances <= min(anchor_limit, 0.22)) & (winners == winner)
            if len(prototypes) > 1:
                strong &= margins >= max(required_margin, 0.12)
            if group_size > 2 or len(valid) != group_size or not np.all(anchor & strong):
                continue
            hint_references = _reference_face_ids(examples[winner], vectors, hint_captures=captures)
            if len(hint_references) < 2:
                continue
            kind = "hint"
            independent_captures = sum(1 for _ in distinct_capture_indexes(captures))
        supported = anchor & (winners == winner)
        eligible = [face_ids[index] for index in np.flatnonzero(supported)]
        ratio = len(eligible) / group_size
        distance = float(np.median(distances[supported]))
        margin = float(np.median(margins[supported]))
        distance_quality = np.clip((anchor_limit - distance) / max(0.12, anchor_limit - 0.18), 0, 1)
        margin_quality = np.clip(margin / 0.16, 0, 1)
        if len(prototypes) > 1:
            score = float(0.40 * ratio + 0.25 * distance_quality + 0.35 * margin_quality)
        else:
            score = float(0.50 * ratio + 0.50 * distance_quality)
        reference_ids = hint_references if kind == "hint" else _reference_face_ids(examples[winner], vectors[supported])
        proposals.append((cluster_id, winner, score, distance, margin, len(eligible), group_size, ratio,
                          json.dumps(eligible), json.dumps(reference_ids), kind, independent_captures))
    return proposals


def refresh_pending_person_suggestions(can_publish=None) -> bool:
    """Publish one coherent generation when it is still current after scoring."""
    next_check = 0.0

    def can_continue():
        nonlocal next_check
        if can_publish is None:
            return True
        current = monotonic()
        if current < next_check:
            return True
        next_check = current + 0.05
        return can_publish()

    with _person_suggestion_epoch_lock:
        if can_publish is not None and not can_publish():
            return False
        epoch = _person_suggestion_epoch
    with closing(get_conn()) as read:
        read.execute("BEGIN")
        state = _person_suggestion_generation(read)
        if state is None or not state["pending"]:
            return False
        generation = int(state["generation"])
        proposals = _collect_person_proposals(read, can_continue)
        if proposals is None:
            return False
        previous_tokens = {}
        if state["unchanged_references"] or state["continuing_review"]:
            # Preserve open reviews only when all published evidence and scores
            # are identical following a change tracked by one of the writers.
            previous_tokens = {
                tuple(row)[:-1]: row["snapshot_token"]
                for row in read.execute(
                    """SELECT cluster_id, person_id, confidence, best_distance, runner_up_margin, support_count,
                              face_count, support_ratio, eligible_face_ids, reference_face_ids, proposal_kind,
                              independent_capture_count, snapshot_token
                       FROM cluster_person_suggestion WHERE status = 'pending' AND generation = ?""",
                    (state["processed_generation"],),
                )
            }

    with _person_suggestion_epoch_lock:
        if epoch != _person_suggestion_epoch or (can_publish is not None and not can_publish()):
            return False
        with closing(get_conn()) as write, write:
            write.execute("BEGIN IMMEDIATE")
            claimed = write.execute(
                """UPDATE person_suggestion_state SET processed_generation = ?
                   WHERE id = 1 AND generation = ? AND processed_generation < ?""",
                (generation, generation, generation),
            )
            if claimed.rowcount != 1:
                return False
            dismissed = {
                row["cluster_id"]: (row["person_id"], row["eligible_face_ids"])
                for row in write.execute(
                    "SELECT cluster_id, person_id, eligible_face_ids FROM cluster_person_suggestion WHERE status = 'dismissed'"
                )
            }
            write.execute("DELETE FROM cluster_person_suggestion WHERE status = 'pending'")
            write.executemany(
                """INSERT OR REPLACE INTO cluster_person_suggestion(
                       cluster_id, person_id, confidence, best_distance, runner_up_margin, support_count,
                       face_count, support_ratio, eligible_face_ids, reference_face_ids,
                       proposal_kind, independent_capture_count, generation, snapshot_token
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ((*proposal, generation, previous_tokens.get(proposal) or uuid4().hex) for proposal in proposals
                 if dismissed.get(proposal[0]) != (proposal[1], proposal[8])),
            )
            write.execute("DELETE FROM person_suggestion_review_cluster")
    return True


def _read_review_suggestion_inputs(cur):
    if cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cluster_review_suggestion'"
    ).fetchone() is None:
        return None

    reference_rows = cur.execute(
        """
        SELECT id, review_status, embedding
        FROM face
        WHERE review_status IN (?, ?)
          AND embedding IS NOT NULL
        ORDER BY id DESC
        LIMIT 6000
        """,
        (FACE_REVIEW_STATUS_UNKNOWN_PERSON, FACE_REVIEW_STATUS_NOT_FACE),
    ).fetchall()
    target_rows = cur.execute(
        """
        SELECT f.id, f.cluster_id, f.embedding
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ?
          AND c.person_id IS NULL
          AND f.embedding IS NOT NULL
        ORDER BY f.cluster_id, f.id
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    dismissed = {
        row[0] for row in cur.execute("SELECT cluster_id FROM cluster_review_suggestion WHERE status = 'dismissed'")
    }
    return reference_rows, target_rows, dismissed, get_clustering_profile(cur)


def _plan_review_suggestions(inputs, check_cancelled=lambda: None) -> list[tuple]:
    reference_rows, target_rows, dismissed, profile = inputs
    if not reference_rows or not target_rows:
        return []
    references: defaultdict[str, list[np.ndarray]] = defaultdict(list)
    for row in reference_rows:
        value = np.frombuffer(row["embedding"], dtype=np.float32)
        if value.size == 512:
            references[str(row["review_status"])].append(value)
    reference_matrices: dict[str, np.ndarray] = {}
    for review_status, values in references.items():
        matrix = np.vstack(values[:3000]).astype(np.float32)
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-12
        reference_matrices[review_status] = matrix

    targets: defaultdict[int, list[np.ndarray]] = defaultdict(list)
    for index, row in enumerate(target_rows):
        if index % 512 == 0:
            check_cancelled()
        value = np.frombuffer(row["embedding"], dtype=np.float32)
        if value.size == 512 and row["cluster_id"] not in dismissed:
            targets[int(row["cluster_id"])].append(value)

    limits = {
        FACE_REVIEW_STATUS_UNKNOWN_PERSON: float(
            np.clip(profile["person_anchor_threshold"] * 0.9, 0.28, 0.42)
        ),
        FACE_REVIEW_STATUS_NOT_FACE: 0.30,
    }
    required_ratios = {
        FACE_REVIEW_STATUS_UNKNOWN_PERSON: 0.78,
        FACE_REVIEW_STATUS_NOT_FACE: 0.88,
    }

    def nearest_distances(values: np.ndarray, refs: np.ndarray) -> np.ndarray:
        best = np.full(values.shape[0], np.inf, dtype=np.float32)
        for start in range(0, refs.shape[0], 512):
            check_cancelled()
            similarities = values @ refs[start : start + 512].T
            best = np.minimum(best, 1.0 - np.max(similarities, axis=1))
        return best

    suggestions = []
    for cluster_id, raw_values in targets.items():
        check_cancelled()
        values = np.vstack(raw_values).astype(np.float32)
        values /= np.linalg.norm(values, axis=1, keepdims=True) + 1e-12
        candidates = []
        for review_status, refs in reference_matrices.items():
            limit = limits[review_status]
            distances = nearest_distances(values, refs)
            supported = distances <= limit
            support_count = int(np.sum(supported))
            support_ratio = support_count / len(values)
            if support_count == 0:
                continue
            median_distance = float(np.median(distances[supported]))
            singleton_is_exceptional = (
                len(values) == 1 and median_distance <= limit - 0.09
            )
            if not singleton_is_exceptional and (
                support_count < 2 or support_ratio < required_ratios[review_status]
            ):
                continue
            distance_quality = float(
                np.clip((limit - median_distance) / max(0.12, limit - 0.12), 0, 1)
            )
            confidence = float(
                np.clip(0.62 * support_ratio + 0.38 * distance_quality, 0, 1)
            )
            candidates.append(
                (confidence, review_status, median_distance, support_count, support_ratio)
            )
        if not candidates:
            continue
        candidates.sort(reverse=True)
        winner = candidates[0]
        if len(candidates) > 1 and winner[0] - candidates[1][0] < 0.06:
            continue
        confidence, review_status, best_distance, support_count, support_ratio = winner
        suggestions.append((cluster_id, review_status, confidence, best_distance, support_count, len(values), support_ratio))
    return suggestions


def _write_review_suggestions(cur, suggestions) -> None:
    cur.execute(
        """
        DELETE FROM cluster_review_suggestion
        WHERE status = 'pending'
           OR cluster_id NOT IN (
               SELECT id FROM cluster WHERE person_id IS NULL
           )
        """
    )
    cur.executemany(
        """
        INSERT INTO cluster_review_suggestion(
            cluster_id, review_status, confidence, best_distance,
            support_count, face_count, support_ratio, status, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', CURRENT_TIMESTAMP)
        """,
        suggestions,
    )


def refresh_review_suggestions(cur=None) -> int:
    """Refresh hints for unnamed active clusters using explicitly classified faces."""
    if cur is None:
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            count = refresh_review_suggestions(conn.cursor())
        invalidate_image_query_cache()
        return count
    inputs = _read_review_suggestion_inputs(cur)
    if inputs is None:
        return 0
    suggestions = _plan_review_suggestions(inputs)
    _write_review_suggestions(cur, suggestions)
    return len(suggestions)


def list_review_suggestions() -> list[dict]:
    """Return review-status proposals with compact face previews."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT s.cluster_id, s.review_status, s.confidence, s.best_distance,
               s.support_count, s.face_count, s.support_ratio,
               (SELECT COUNT(*) FROM face f WHERE f.cluster_id = s.cluster_id
                AND f.review_status = ?) AS current_face_count
        FROM cluster_review_suggestion s
        JOIN cluster c ON c.id = s.cluster_id AND c.person_id IS NULL
        WHERE s.status = 'pending'
          AND EXISTS (
              SELECT 1 FROM face f WHERE f.cluster_id = s.cluster_id AND f.review_status = ?
          )
        ORDER BY s.confidence DESC, s.face_count DESC
        """,
        (FACE_REVIEW_STATUS_ACTIVE, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchall()
    result = []
    for row in rows:
        previews = conn.execute(
            "SELECT id FROM face WHERE cluster_id = ? AND review_status = ? ORDER BY id LIMIT 6",
            (row["cluster_id"], FACE_REVIEW_STATUS_ACTIVE),
        ).fetchall()
        result.append(
            {
                "cluster_id": int(row["cluster_id"]),
                "review_status": row["review_status"],
                "confidence": float(row["confidence"]),
                "best_distance": float(row["best_distance"]),
                "support_count": int(row["support_count"]),
                "face_count": int(row["current_face_count"]),
                "support_ratio": float(row["support_ratio"]),
                "recommended": float(row["confidence"]) >= 0.80,
                "preview_face_ids": [int(item["id"]) for item in previews],
            }
        )
    conn.close()
    return result


def dismiss_review_suggestion(cluster_id: int, expected_status: str | None = None) -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        UPDATE cluster_review_suggestion
        SET status = 'dismissed', updated_at = CURRENT_TIMESTAMP
        WHERE cluster_id = ? AND status = 'pending'
          AND (? IS NULL OR review_status = ?)
        """,
        (int(cluster_id), expected_status, expected_status),
    )
    if cur.rowcount == 0:
        conn.close()
        raise LookupError("Review suggestion not found")
    conn.commit()
    conn.close()


def accept_review_suggestions(
    cluster_ids: list[int],
    expected_statuses: dict[str, str] | None = None,
    expected_face_ids: dict[str, list[int]] | None = None,
    *, record_history: bool = False,
):
    normalized_ids = sorted({int(value) for value in cluster_ids if int(value) > 0})
    if not normalized_ids:
        raise ValueError("No cluster_ids supplied")
    if expected_statuses is not None and (
        not isinstance(expected_statuses, dict)
        or expected_statuses.keys() != {str(cluster_id) for cluster_id in normalized_ids}
        or any(
            status not in (FACE_REVIEW_STATUS_UNKNOWN_PERSON, FACE_REVIEW_STATUS_NOT_FACE)
            for status in expected_statuses.values()
        )
    ):
        raise ValueError("Die Aussortierkategorien sind ungültig.")
    if expected_face_ids is not None and (
        not isinstance(expected_face_ids, dict)
        or expected_face_ids.keys() != {str(cluster_id) for cluster_id in normalized_ids}
        or any(
            not isinstance(ids, list) or not ids or not all(map(_valid_proposal_id, ids))
            or len(ids) != len(set(ids))
            for ids in expected_face_ids.values()
        )
    ):
        raise ValueError("Die geprüfte Gesichtsauswahl ist ungültig.")
    selected_clusters = json.dumps(normalized_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        # Keep the eligibility check and the move in the same writer transaction.
        # A person assignment may have won since the archive proposal was shown.
        cur.execute("BEGIN IMMEDIATE")
        rows = cur.execute(
            """
            SELECT s.cluster_id, s.review_status
            FROM cluster_review_suggestion s
            JOIN cluster c ON c.id = s.cluster_id AND c.person_id IS NULL
            WHERE s.status = 'pending' AND s.cluster_id IN (SELECT value FROM json_each(?))
              AND EXISTS (
                  SELECT 1 FROM face f WHERE f.cluster_id = s.cluster_id AND f.review_status = ?
              )
            """,
            (selected_clusters, FACE_REVIEW_STATUS_ACTIVE),
        ).fetchall()
        if len(rows) != len(normalized_ids) or (
            expected_statuses is not None
            and any(expected_statuses[str(row["cluster_id"])] != row["review_status"] for row in rows)
        ):
            raise ValueError("Mindestens ein Aussortiervorschlag hat sich geändert. Prüfe die aktualisierte Liste.")
        selected = defaultdict(list)
        for face in cur.execute(
            """SELECT id, cluster_id FROM face
               WHERE cluster_id IN (SELECT value FROM json_each(?)) AND review_status = ? ORDER BY id""",
            (selected_clusters, FACE_REVIEW_STATUS_ACTIVE),
        ):
            selected[face["cluster_id"]].append(face["id"])
        if expected_face_ids is not None and any(
            selected[cluster_id] != sorted(expected_face_ids[str(cluster_id)]) for cluster_id in normalized_ids
        ):
            raise ValueError("Mindestens ein Aussortiervorschlag hat sich geändert. Prüfe die aktualisierte Liste.")

        def mutate():
            for row in rows:
                cur.execute(
                    "UPDATE face SET cluster_id = NULL, review_status = ? WHERE cluster_id = ? AND review_status = ?",
                    (row["review_status"], row["cluster_id"], FACE_REVIEW_STATUS_ACTIVE),
                )
            cur.execute(
                "DELETE FROM cluster_review_suggestion WHERE cluster_id IN (SELECT value FROM json_each(?))",
                (selected_clusters,),
            )
            _delete_empty_clusters(cur)
            return len(normalized_ids)

        face_ids = [face_id for members in selected.values() for face_id in members]
        result = record_face_action(cur, face_ids, "accept_review_suggestions", mutate) if record_history else mutate()
    invalidate_image_query_cache()
    return result


_PUBLISHED_PERSON_SUGGESTIONS = """
    SELECT s.*, p.name AS person_name
    FROM cluster_person_suggestion s
    JOIN cluster c ON c.id = s.cluster_id AND c.person_id IS NULL
    JOIN person p ON p.id = s.person_id
    JOIN person_suggestion_state state ON state.id = 1
        AND s.generation = state.processed_generation
    WHERE s.status = 'pending' AND s.snapshot_token IS NOT NULL
        AND s.eligible_face_ids IS NOT NULL AND s.reference_face_ids IS NOT NULL
        AND s.proposal_kind IS NOT NULL AND s.independent_capture_count IS NOT NULL
"""

_UNCHANGED_SUGGESTION_MEMBERSHIP = """
    s.face_count = (SELECT COUNT(*) FROM face
                    WHERE cluster_id = s.cluster_id AND review_status = 'active')
"""


def _proposal_token(row) -> str:
    return f"{_person_suggestion_epoch}.{row['snapshot_token']}"


def list_person_suggestions() -> list[dict]:
    """Return current snapshots without presenting other cluster faces as evidence."""
    suggestions, _, _, _ = get_person_suggestion_snapshot()
    return suggestions


def get_person_suggestion_snapshot() -> tuple[list[dict], bool, str, bool]:
    """Read published suggestions and whether they can still be reviewed."""
    with _person_suggestion_epoch_lock, closing(get_conn()) as conn:
        conn.execute("BEGIN")
        state = _person_suggestion_generation(conn)
        pending = bool(state["pending"])
        reviewable = state["unchanged_references"] or state["continuing_review"]
        if not reviewable:
            return [], pending, _person_suggestion_epoch, False
        unchanged = f"AND {_UNCHANGED_SUGGESTION_MEMBERSHIP}" if pending else ""
        rows = conn.execute(
            f"""{_PUBLISHED_PERSON_SUGGESTIONS} {unchanged}
                ORDER BY p.name COLLATE NOCASE, s.confidence DESC, s.face_count DESC, s.cluster_id"""
        )
        result = []
        for row in rows:
            face_ids = json.loads(row["eligible_face_ids"])
            result.append({
                "cluster_id": int(row["cluster_id"]),
                "person_id": int(row["person_id"]),
                "person_name": row["person_name"],
                "confidence": float(row["confidence"]),
                "best_distance": float(row["best_distance"]),
                "runner_up_margin": float(row["runner_up_margin"]),
                "support_count": int(row["support_count"]),
                "face_count": int(row["face_count"]),
                "support_ratio": float(row["support_ratio"]),
                "recommended": row["proposal_kind"] == "group" and float(row["confidence"]) >= 0.72,
                "proposal_kind": row["proposal_kind"],
                "independent_capture_count": int(row["independent_capture_count"]),
                "proposal_token": _proposal_token(row),
                "face_ids": face_ids,
                "preview_face_ids": face_ids[:_PERSON_SUGGESTION_PREVIEW_LIMIT],
                "reference_face_ids": json.loads(row["reference_face_ids"]),
            })
        return result, pending, _person_suggestion_epoch, True


def _require_person_suggestion(cur, cluster_id: int, proposal_token: str, state):
    row = cur.execute(
        f"""{_PUBLISHED_PERSON_SUGGESTIONS}
            AND s.cluster_id = ?
            AND (state.generation = state.processed_generation OR {_UNCHANGED_SUGGESTION_MEMBERSHIP})""",
        (cluster_id,),
    ).fetchone()
    if row is None or proposal_token != _proposal_token(row):
        raise StalePersonSuggestionError()
    if not (state["unchanged_references"] or state["continuing_review"]):
        raise StalePersonSuggestionError(
            "Die Prüfdaten haben sich geändert. Sobald die Vorschläge aktualisiert sind, kannst du sie erneut prüfen."
        )
    return row


def dismiss_person_suggestion(cluster_id: int, proposal_token: str | None = None) -> None:
    """Dismiss the exact proposal the client reviewed."""
    if not proposal_token:
        raise StalePersonSuggestionError()
    with _interactive_person_suggestion_lock(), closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _person_suggestion_generation(conn)
        row = _require_person_suggestion(conn, cluster_id, proposal_token, state)
        if state["continuing_review"]:
            competitors = _new_person_suggestion_competitors(conn, row["person_id"])
            if len(competitors):
                faces = conn.execute(
                    "SELECT embedding FROM face WHERE cluster_id = ? AND review_status = ?",
                    (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
                )
                _validate_new_competing_evidence(conn, row, faces, competitors)
        conn.execute(
            """UPDATE cluster_person_suggestion SET status = 'dismissed', updated_at = CURRENT_TIMESTAMP
               WHERE cluster_id = ?""",
            (cluster_id,),
        )
    invalidate_image_query_cache()


def accept_person_suggestions(person_id: int, cluster_ids: list[int]) -> int:
    """Reject legacy whole-cluster confirmation without an evidence snapshot."""
    raise StalePersonSuggestionError()


def _valid_proposal_id(value):
    return type(value) is int and 0 < value <= 2**63 - 1


def _validate_proposal_photo_choices(cur, selections):
    choices = {row["id"]: (person_id, row, _proposal_box(row)) for person_id, row in selections}
    photos = defaultdict(set)
    for _, row, box in choices.values():
        if box is not None:
            for field, value in _same_photo_keys(row):
                photos[field].add(value)
    if not photos:
        return
    with_metadata = assignment_metadata_available(cur)
    metadata_join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if with_metadata else ""
    trust_field = "m.trusted_person_id" if with_metadata else "NULL"
    related = cur.execute(f"""
        SELECT f.id, f.image_id, f.review_status, c.person_id, {trust_field} AS trusted_person_id,
               i.content_hash, i.visual_hash, {_FACE_BOX_FIELDS}
        FROM face f JOIN image i ON i.id = f.image_id LEFT JOIN cluster c ON c.id = f.cluster_id
        {metadata_join}
        WHERE f.image_id IN (
            SELECT value FROM json_each(?)
            UNION SELECT id FROM image WHERE content_hash IN (SELECT value FROM json_each(?))
            UNION SELECT id FROM image WHERE visual_hash IN (SELECT value FROM json_each(?))
        )
    """, tuple(json.dumps(sorted(photos[field])) for field in ("image_id", "content_hash", "visual_hash"))).fetchall()
    rejected = defaultdict(set)
    if with_metadata:
        for row in cur.execute("""
            SELECT face_id, person_id FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))
        """, (json.dumps([row["id"] for row in related]),)):
            rejected[row["face_id"]].add(row["person_id"])
    by_photo = defaultdict(dict)
    for related_row in related:
        other_box = _proposal_box(related_row)
        if other_box is not None:
            for key in _same_photo_keys(related_row):
                by_photo[key][related_row["id"]] = (related_row, other_box)
    conflicts = set()
    for id_, (person_id, row, box) in choices.items():
        if box is None:
            continue
        neighbors = {}
        for key in _same_photo_keys(row):
            neighbors.update(by_photo.get(key, {}))
        for other_id, (other, other_box) in neighbors.items():
            if other_id == id_:
                continue
            overlap = face_boxes_overlap(box, other_box)
            if overlap and person_id in rejected.get(other_id, ()):
                conflicts.add((id_,))
            if other_id in choices:
                same_target = person_id == choices[other_id][0]
                if same_target != overlap:
                    conflicts.add(tuple(sorted((id_, other_id))))
            elif other["review_status"] == FACE_REVIEW_STATUS_ACTIVE and other["person_id"] is not None:
                if _named_photo_conflict(person_id, other["person_id"], other["trusted_person_id"], overlap):
                    conflicts.add((id_,))
    if conflicts:
        raise PersonSuggestionPhotoConflict(conflicts)


def _validate_person_proposal_proof(cur, row, active_faces, eligible_ids):
    references = json.loads(row["reference_face_ids"])
    if row["proposal_kind"] not in ("group", "hint") or not references or len(set(references)) != len(references):
        raise StalePersonSuggestionError()
    exclusion = """AND NOT EXISTS (SELECT 1 FROM face_person_rejection r
                                    WHERE r.face_id = f.id AND r.person_id = c.person_id)""" if assignment_metadata_available(cur) else ""
    reference_rows = cur.execute(f"""
        SELECT f.id, f.image_id, f.embedding, {_CAPTURE_FIELDS}
        FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
        WHERE f.review_status = ? AND c.person_id = ? AND f.id IN (SELECT value FROM json_each(?))
        {exclusion}
    """, (FACE_REVIEW_STATUS_ACTIVE, row["person_id"], json.dumps(references))).fetchall()
    valid_refs, reference_vectors = _valid_face_vectors(reference_rows)
    usable, vectors = _valid_face_vectors([face for face in active_faces if face["id"] in eligible_ids])
    if len(valid_refs) != len(references) or len(usable) != len(eligible_ids):
        raise StalePersonSuggestionError()
    captures = [capture_evidence(face) for face in usable]
    independent = sum(1 for _ in distinct_capture_indexes(captures))
    if independent != row["independent_capture_count"] or (row["proposal_kind"] == "group" and independent < 3):
        raise StalePersonSuggestionError()
    if row["proposal_kind"] == "hint":
        reference_captures = [capture_evidence(face) for face in valid_refs]
        if (len(usable) > 2 or len(list(distinct_capture_indexes(reference_captures))) < 2
                or any(same_capture(ref, target) for ref in reference_captures for target in captures)
                or not np.all(vectors @ reference_vectors.T >= 1 - 0.22 - 1e-6)):
            raise StalePersonSuggestionError()


def _new_person_suggestion_competitors(cur, person_id):
    rows = cur.execute(
        """SELECT f.embedding FROM person_suggestion_review_cluster added
           JOIN cluster c ON c.id = added.cluster_id
           JOIN face f ON f.cluster_id = c.id
           WHERE c.person_id <> ? AND f.review_status = ?""",
        (person_id, FACE_REVIEW_STATUS_ACTIVE),
    )
    return _valid_face_vectors(rows)[1]


def _validate_new_competing_evidence(cur, proposal, active_faces, competitors):
    """Conservatively check added prototypes without rescoring the library."""
    if not len(competitors):
        return
    _, vectors = _valid_face_vectors(active_faces)
    profile = get_clustering_profile(cur)
    anchor = profile["person_anchor_threshold"]
    margin = profile["ambiguity_margin"]
    if proposal["proposal_kind"] == "hint":
        anchor, margin = min(anchor, 0.22), max(margin, 0.12)
    # Each new prototype is a normalized face from its newly named cluster.
    # Using all of that cluster's faces bounds the possible change to the margin.
    minimum_similarity = 1 - anchor - margin - 1e-6
    for start in range(0, len(vectors), 256):
        if np.any(vectors[start:start + 256] @ competitors.T >= minimum_similarity):
            raise StalePersonSuggestionError(
                "Eine gerade bestätigte Zuordnung kann zu denselben Gesichtern passen. "
                "Prüfe diesen Vorschlag nach der Aktualisierung erneut."
            )


def _continue_person_suggestion_review(cur, state, new_clusters):
    if not state["continuing_review"]:
        cur.execute("DELETE FROM person_suggestion_review_cluster")
    (prior_face_count,) = cur.execute(
        "SELECT COALESCE(SUM(face_count), 0) FROM person_suggestion_review_cluster"
    ).fetchone()
    if prior_face_count + sum(count for _, count in new_clusters) > _PERSON_SUGGESTION_REVIEW_FACE_LIMIT:
        # Waiting for the next published generation is safer than omitting evidence.
        return
    cur.executemany("INSERT INTO person_suggestion_review_cluster VALUES (?, ?)", new_clusters)
    cur.execute(
        """UPDATE person_suggestion_review_state
           SET generation = (SELECT generation FROM person_suggestion_state WHERE id = 1), processed_generation = ?
           WHERE id = 1""",
        (state["processed_generation"],),
    )


def accept_person_suggestion_assignments(assignments: list[dict], *, record_history: bool = False):
    """Assign only the explicitly confirmed faces from current proposals."""
    if not isinstance(assignments, list) or not assignments:
        raise ValueError("Wähle mindestens einen Personenvorschlag aus.")
    normalized = []
    seen_clusters = set()
    for assignment in assignments:
        if not isinstance(assignment, dict):
            raise ValueError("Die Auswahl der Personenvorschläge ist ungültig.")
        person_id = assignment.get("person_id")
        cluster_id = assignment.get("cluster_id")
        token = assignment.get("proposal_token")
        scope = assignment.get("scope")
        face_ids = assignment.get("face_ids")
        if (not _valid_proposal_id(person_id) or not _valid_proposal_id(cluster_id)
                or not isinstance(token, str) or not token or scope not in ("preview", "detail")
                or not isinstance(face_ids, list) or not face_ids or not all(map(_valid_proposal_id, face_ids))):
            raise ValueError("Bestätige eine konkrete Auswahl geprüfter Gesichter.")
        if cluster_id in seen_clusters or len(face_ids) != len(set(face_ids)):
            raise ValueError("Jedes Gesicht und jeder Vorschlag darf nur einmal bestätigt werden.")
        seen_clusters.add(cluster_id)
        normalized.append((person_id, cluster_id, token, scope, face_ids))

    with _interactive_person_suggestion_lock(), closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        state = _person_suggestion_generation(cur)
        # Validate every selection before changing any assignment or generation.
        selections = []
        competitors_by_person = {}
        for person_id, cluster_id, token, scope, face_ids in normalized:
            row = _require_person_suggestion(cur, cluster_id, token, state)
            eligible = json.loads(row["eligible_face_ids"])
            proof_ids = set(eligible)
            if len(proof_ids) != len(eligible):
                raise StalePersonSuggestionError()
            if scope == "preview":
                if row["proposal_kind"] == "hint":
                    raise StalePersonSuggestionError()
                eligible = eligible[:_PERSON_SUGGESTION_PREVIEW_LIMIT]
            if row["person_id"] != person_id or not set(face_ids).issubset(eligible):
                raise StalePersonSuggestionError()
            if assignment_metadata_available(cur) and cur.execute(
                """SELECT 1 FROM face_person_rejection
                   WHERE person_id = ? AND face_id IN (SELECT value FROM json_each(?)) LIMIT 1""",
                (person_id, json.dumps(face_ids)),
            ).fetchone() is not None:
                raise StalePersonSuggestionError()
            active_faces = cur.execute(
                f"""SELECT f.id, f.image_id, f.embedding, {_CAPTURE_FIELDS}, {_FACE_BOX_FIELDS}
                    FROM face f JOIN image i ON i.id = f.image_id
                    WHERE f.cluster_id = ? AND f.review_status = ? ORDER BY f.id""",
                (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
            ).fetchall()
            if len(active_faces) != row["face_count"] or not set(face_ids).issubset(face["id"] for face in active_faces):
                raise StalePersonSuggestionError()
            _validate_person_proposal_proof(cur, row, active_faces, proof_ids)
            if state["continuing_review"]:
                if person_id not in competitors_by_person:
                    competitors_by_person[person_id] = _new_person_suggestion_competitors(cur, person_id)
                _validate_new_competing_evidence(cur, row, active_faces, competitors_by_person[person_id])
            selected_ids = set(face_ids)
            selections.extend((person_id, face) for face in active_faces if face["id"] in selected_ids)

        _validate_proposal_photo_choices(cur, selections)
        new_clusters = []

        def mutate():
            for person_id, cluster_id, _token, _scope, face_ids in normalized:
                new_cluster = _create_cluster_for_faces(cur, face_ids, person_id=person_id)
                new_clusters.append((new_cluster, len(face_ids)))
                record_assignment_provenance(cur, face_ids, "accepted")
                cur.execute("DELETE FROM cluster_person_suggestion WHERE cluster_id = ?", (cluster_id,))
                cur.execute("DELETE FROM cluster_review_suggestion WHERE cluster_id = ?", (cluster_id,))
            _delete_empty_clusters(cur)
            mark_persons_dirty_for_recluster(cur, [person_id for person_id, *_ in normalized])
            return len(normalized)

        selected = [face_id for *_, face_ids in normalized for face_id in face_ids]
        result = record_face_action(cur, selected, "accept_person_suggestions", mutate) if record_history else mutate()
        _continue_person_suggestion_review(cur, state, new_clusters)
    invalidate_image_query_cache()
    return result


def assign_cluster_to_person(cluster_id: int, person_name: str):
    """Assign a cluster to an existing or newly created person.

    Args:
        cluster_id: Cluster identifier to update.
        person_name: Unique person display name.
    """
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        active_face_ids = [
            row["id"] for row in cur.execute(
                "SELECT id FROM face WHERE cluster_id = ? AND review_status = ? ORDER BY id",
                (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
            )
        ]
        if not active_face_ids:
            raise LookupError(f"Cluster {cluster_id} has no active faces")
        cluster_row = cur.execute(
            """
            SELECT
                c.id,
                c.person_id,
                p.id AS resolved_person_id
            FROM cluster c
            LEFT JOIN person p ON p.id = c.person_id
            WHERE c.id = ?
            """,
            (cluster_id,),
        ).fetchone()
        if cluster_row is None:
            cur.execute(
                "INSERT INTO cluster(id, label, person_id) VALUES (?, NULL, NULL)",
                (cluster_id,),
            )
            logger.warning(
                "Recreated missing cluster row %s during person assignment",
                cluster_id,
            )
        elif (
            cluster_row["person_id"] is not None
            and cluster_row["resolved_person_id"] is None
        ):
            cur.execute(
                "UPDATE cluster SET person_id = NULL WHERE id = ?",
                (cluster_id,),
            )
            logger.warning(
                "Cleared broken person reference %s from cluster %s during assignment",
                cluster_row["person_id"],
                cluster_id,
            )
        _assign_face_selection_to_person(cur, active_face_ids, person_name)
    invalidate_image_query_cache()


def rename_cluster(cluster_id: int, label: str):
    """Rename one cluster without changing its assignments."""
    normalized_label = (label or "").strip()
    if not normalized_label:
        raise ValueError("Missing cluster label")

    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "UPDATE cluster SET label = ? WHERE id = ?",
        (normalized_label, cluster_id),
    )
    if cur.rowcount == 0:
        conn.close()
        raise LookupError(f"Cluster {cluster_id} not found")
    conn.commit()
    conn.close()
    invalidate_image_query_cache()


class StalePersonRenameTargetError(ValueError):
    """The name has a different owner from the one the user confirmed."""

    def __init__(self, message: str, conflict: dict | None = None):
        super().__init__(message)
        self.conflict = conflict


class PersonChangedError(StalePersonRenameTargetError):
    """The person's full name differs from the one the form was based on."""


_UNGUARDED_PERSON_RENAME = object()
PERSON_NAME_PART_FIELDS = ("first_name", "last_name", "nickname")
MISSING_PERSON_NAME_PART_MESSAGE = "Gib mindestens einen Vor-, Nach- oder Spitznamen ein."


def _rename_person_in_transaction(cur, person_id, normalized_name, expected_target_person_id, expected_source_name):
    source = cur.execute("SELECT name FROM person WHERE id = ?", (person_id,)).fetchone()
    if source is None:
        raise LookupError(f"Person {person_id} not found")
    if expected_source_name is not None and source["name"] != expected_source_name:
        raise StalePersonRenameTargetError("Die Person wurde inzwischen umbenannt. Lade das Profil neu.")

    if expected_target_person_id is _UNGUARDED_PERSON_RENAME:
        canonical_person_id = _resolve_person_id(cur, normalized_name)
    else:
        # Resolve the confirmed target while holding the writer transaction.
        targets = cur.execute(
            "SELECT id, name FROM person WHERE id != ? AND person_name_key(name) = ? ORDER BY id",
            (person_id, normalize_person_name_key(normalized_name)),
        ).fetchall()
        target_ids = [row["id"] for row in targets]
        expected_ids = [] if expected_target_person_id is None else [expected_target_person_id]
        if target_ids != expected_ids:
            conflict = {"id": targets[0]["id"], "name": targets[0]["name"]} if targets else None
            raise StalePersonRenameTargetError(
                "Das Namensziel hat sich geändert. Prüfe den Namen und die Personen erneut.", conflict,
            )
        canonical_person_id = person_id if expected_target_person_id is None else expected_target_person_id
        if canonical_person_id == person_id:
            cur.execute("UPDATE person SET name = ? WHERE id = ? AND name != ?",
                        (normalized_name, person_id, normalized_name))

    if canonical_person_id != person_id:
        moved_faces = [row["id"] for row in cur.execute(
            """SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id
               WHERE c.person_id = ? AND f.review_status = ?""",
            (person_id, FACE_REVIEW_STATUS_ACTIVE),
        )]
        cur.execute(
            "UPDATE cluster SET person_id = ? WHERE person_id = ?",
            (canonical_person_id, person_id),
        )
        record_assignment_provenance(cur, moved_faces, "manual")
        clear_person_rejection(cur, moved_faces, canonical_person_id)
        cur.execute("DELETE FROM person WHERE id = ?", (person_id,))
    # A merge target keeps its parts; a renamed person is split again.
    sync_person_name_parts(cur, canonical_person_id)
    return canonical_person_id


def _write_person_name_parts(cur, person_id: int, name_parts: dict) -> None:
    """Store edited parts without touching ``name`` (its triggers stay silent)."""
    if not name_parts:
        cur.execute("UPDATE person SET name_needs_review = 0 WHERE id = ? AND name_needs_review != 0", (person_id,))
        return
    current = cur.execute(
        "SELECT first_name, last_name, nickname FROM person WHERE id = ?", (person_id,),
    ).fetchone()
    if current is None:
        raise LookupError(f"Person {person_id} not found")
    values = [name_parts[field] if field in name_parts else current[field] for field in PERSON_NAME_PART_FIELDS]
    if not any(values):
        raise ValueError(MISSING_PERSON_NAME_PART_MESSAGE)
    cur.execute(
        """UPDATE person
           SET first_name = ?, last_name = ?, nickname = ?,
               name_parts_basis = name, name_needs_review = 0
           WHERE id = ?""",
        (*values, person_id),
    )


def _record_person_change(cur, person_id, merge_target_person_id, mutate, record_history):
    """Journal a confirmed rename or merge; an unguarded legacy rename stays unrecorded."""
    if (not record_history or merge_target_person_id is _UNGUARDED_PERSON_RENAME
            or not face_action_watch_available(cur)):
        return mutate(), None
    if merge_target_person_id is None:
        return record_person_rename(cur, person_id, mutate)
    return record_person_merge(cur, person_id, merge_target_person_id, mutate)


def rename_person(
    person_id: int,
    name: str,
    *,
    expected_target_person_id=_UNGUARDED_PERSON_RENAME,
    expected_source_name=None,
    record_history: bool = False,
):
    """Rename or explicitly merge a person while keeping assigned clusters attached.

    With ``record_history`` it returns the person id and the journaled action.
    """
    normalized_name = (name or "").strip()
    if not normalized_name:
        raise ValueError("Missing person_name")
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        canonical_person_id, history_action = _record_person_change(
            cur, person_id, expected_target_person_id,
            lambda: _rename_person_in_transaction(
                cur, person_id, normalized_name, expected_target_person_id, expected_source_name,
            ),
            record_history,
        )
    invalidate_image_query_cache()
    return (canonical_person_id, history_action) if record_history else canonical_person_id


def update_person_names(
    person_id: int,
    *,
    expected_name: str | None,
    name_parts: dict,
    name: str | None = None,
    expected_target_person_id=None,
    expected_source_name=None,
    record_history: bool = False,
) -> tuple:
    """Write edited name parts and, if it changes, the full name in one transaction.

    Returns the resulting person id and whether the full name changed, plus
    the journaled action with ``record_history``. A confirmed merge keeps the
    target's parts.
    """
    normalized_name = (name or "").strip() or None
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute("SELECT name FROM person WHERE id = ?", (person_id,)).fetchone()
        if row is None:
            raise LookupError(f"Person {person_id} not found")
        if expected_name is not None and row["name"] != expected_name:
            raise PersonChangedError("Die Person wurde inzwischen geändert. Lade sie erneut.")
        renamed = normalized_name is not None and normalized_name != row["name"]

        def mutate():
            result_person_id = person_id
            if renamed:
                result_person_id = _rename_person_in_transaction(
                    cur, person_id, normalized_name, expected_target_person_id, expected_source_name,
                )
            # A rename without parts keeps the review mark its new split may set.
            if result_person_id == person_id and (name_parts or not renamed):
                _write_person_name_parts(cur, person_id, name_parts)
            return result_person_id

        result_person_id, history_action = _record_person_change(
            cur, person_id, expected_target_person_id if renamed else None, mutate, record_history,
        )
    if renamed:
        invalidate_image_query_cache()
    else:
        invalidate_query_cache_tags(QUERY_CACHE_TAG_PERSONS)
    return (result_person_id, renamed, history_action) if record_history else (result_person_id, renamed)


def delete_person(person_id: int, reassignment_group: str):
    """Delete one person and reclassify all assigned faces."""
    normalized_group = normalize_face_review_group(reassignment_group)
    conn = get_conn()
    cur = conn.cursor()
    person_row = cur.execute(
        "SELECT id FROM person WHERE id = ?",
        (person_id,),
    ).fetchone()
    if person_row is None:
        conn.close()
        raise LookupError(f"Person {person_id} not found")

    cluster_ids = [
        row["id"]
        for row in cur.execute(
            "SELECT id FROM cluster WHERE person_id = ?",
            (person_id,),
        ).fetchall()
    ]

    if cluster_ids:
        placeholders = ",".join("?" for _ in cluster_ids)
        if normalized_group == REVIEW_GROUP_UNASSIGNED:
            face_ids = [
                int(row["id"])
                for row in cur.execute(
                    f"""
                    SELECT id
                    FROM face
                    WHERE cluster_id IN ({placeholders})
                    """,
                    (*cluster_ids,),
                ).fetchall()
            ]
            cur.execute(
                f"""
                UPDATE face
                SET cluster_id = NULL, review_status = ?
                WHERE cluster_id IN ({placeholders})
                """,
                (FACE_REVIEW_STATUS_ACTIVE, *cluster_ids),
            )
            _recluster_active_faces_into_inbox(cur, face_ids)
        elif normalized_group == REVIEW_GROUP_UNKNOWN_PERSON:
            face_ids = [
                int(row["id"])
                for row in cur.execute(
                    f"""
                    SELECT id
                    FROM face
                    WHERE cluster_id IN ({placeholders})
                    """,
                    (*cluster_ids,),
                ).fetchall()
            ]
            _move_faces_to_hidden_review_status(
                cur,
                face_ids,
                FACE_REVIEW_STATUS_UNKNOWN_PERSON,
            )
        else:
            face_ids = [
                int(row["id"])
                for row in cur.execute(
                    f"""
                    SELECT id
                    FROM face
                    WHERE cluster_id IN ({placeholders})
                    """,
                    (*cluster_ids,),
                ).fetchall()
            ]
            _move_faces_to_hidden_review_status(
                cur,
                face_ids,
                FACE_REVIEW_STATUS_NOT_FACE,
            )

    cur.execute("DELETE FROM person WHERE id = ?", (person_id,))
    _delete_empty_clusters(cur)
    conn.commit()
    conn.close()
    invalidate_image_query_cache()


def remove_face_from_cluster(face_id: int):
    """Remove one face from its cluster.

    Args:
        face_id: Face identifier to update.
    """
    conn = get_conn()
    cur = conn.cursor()
    source_row = cur.execute(
        "SELECT cluster_id FROM face WHERE id = ?",
        (face_id,),
    ).fetchone()
    excluded_cluster_ids = (
        {int(source_row["cluster_id"])}
        if source_row is not None and source_row["cluster_id"] is not None
        else set()
    )
    cur.execute(
        """
        UPDATE face
        SET cluster_id = NULL, review_status = ?
        WHERE id = ?
        """,
        (FACE_REVIEW_STATUS_ACTIVE, face_id),
    )
    _recluster_active_faces_into_inbox(
        cur,
        [face_id],
        excluded_cluster_ids=excluded_cluster_ids,
    )
    _delete_empty_clusters(cur)
    conn.commit()
    conn.close()
    invalidate_image_query_cache()


def list_face_review_groups():
    """List non-cluster review queues with their face and cluster counts."""
    return app_cache.get_or_set(
        ("face_review_groups",),
        _load_face_review_groups,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_CLUSTERS, QUERY_CACHE_TAG_IMAGES},
    )


def _load_face_review_groups():
    """Run the review-queue count query (uncached)."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT review_group, face_count, cluster_count
        FROM (
            SELECT
                ? AS review_group,
                COUNT(*) AS face_count,
                COUNT(DISTINCT COALESCE(CAST(cluster_id AS TEXT), 'face:' || CAST(id AS TEXT))) AS cluster_count
            FROM face
            WHERE review_status = ? AND cluster_id IS NULL

            UNION ALL

            SELECT
                ? AS review_group,
                COUNT(*) AS face_count,
                COUNT(DISTINCT COALESCE(CAST(cluster_id AS TEXT), 'face:' || CAST(id AS TEXT))) AS cluster_count
            FROM face
            WHERE review_status = ?

            UNION ALL

            SELECT
                ? AS review_group,
                COUNT(*) AS face_count,
                COUNT(DISTINCT COALESCE(CAST(cluster_id AS TEXT), 'face:' || CAST(id AS TEXT))) AS cluster_count
            FROM face
            WHERE review_status = ?
        )
        ORDER BY CASE review_group
            WHEN ? THEN 0
            WHEN ? THEN 1
            ELSE 2
        END
        """,
        (
            REVIEW_GROUP_UNASSIGNED,
            FACE_REVIEW_STATUS_ACTIVE,
            REVIEW_GROUP_UNKNOWN_PERSON,
            FACE_REVIEW_STATUS_UNKNOWN_PERSON,
            REVIEW_GROUP_NOT_FACE,
            FACE_REVIEW_STATUS_NOT_FACE,
            REVIEW_GROUP_UNASSIGNED,
            REVIEW_GROUP_UNKNOWN_PERSON,
        ),
    ).fetchall()
    conn.close()
    labels = {
        REVIEW_GROUP_UNASSIGNED: "Nicht zugewiesen",
        REVIEW_GROUP_UNKNOWN_PERSON: "Unbekannte Personen",
        REVIEW_GROUP_NOT_FACE: "Keine Gesichter",
    }
    return [
        {
            "group_key": row["review_group"],
            "label": labels[row["review_group"]],
            "face_count": int(row["face_count"]),
            "cluster_count": int(row["cluster_count"]),
        }
        for row in rows
    ]


def get_faces_for_review_group(group_key: str):
    """Load faces for one face review queue."""
    normalized_group = normalize_face_review_group(group_key)
    conn = get_conn()
    if normalized_group == REVIEW_GROUP_UNASSIGNED:
        where_clause = "f.review_status = ? AND f.cluster_id IS NULL"
        params = (FACE_REVIEW_STATUS_ACTIVE,)
    else:
        where_clause = "f.review_status = ?"
        params = (normalized_group,)
    rows = conn.execute(
        f"""
        SELECT
            f.id, f.image_id,
            f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.cluster_id,
            p.name AS person_name, f.review_status
        FROM face f
        LEFT JOIN cluster c ON c.id = f.cluster_id
        LEFT JOIN person p ON p.id = c.person_id
        WHERE {where_clause}
        ORDER BY f.image_id ASC, f.id ASC
        """,
        params,
    ).fetchall()
    conn.close()
    labels = {
        REVIEW_GROUP_UNASSIGNED: "Nicht zugewiesen",
        REVIEW_GROUP_UNKNOWN_PERSON: "Unbekannte Personen",
        REVIEW_GROUP_NOT_FACE: "Keine Gesichter",
    }
    return {
        "group_key": normalized_group,
        "label": labels[normalized_group],
        "face_count": len(rows),
        "cluster_count": len(
            {
                row["cluster_id"] if row["cluster_id"] is not None else f"face:{row['id']}"
                for row in rows
            }
        ),
        "faces": [_face_row_to_dict(row) for row in rows],
    }


def remove_faces_from_cluster(cluster_id: int, face_ids, *, expected_faces=None):
    """Detach selected faces from one cluster while keeping them reviewable."""
    normalized_face_ids = _normalize_face_ids(face_ids)
    placeholders = ",".join("?" for _ in normalized_face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if expected_faces is not None:
            _face_assignment_rows(cur, normalized_face_ids, expected_faces)
        matching_ids = [
            row["id"] for row in cur.execute(
                f"SELECT id FROM face WHERE cluster_id = ? AND id IN ({placeholders})",
                (cluster_id, *normalized_face_ids),
            )
        ]
        if expected_faces is not None and len(matching_ids) != len(normalized_face_ids):
            raise StaleFaceAssignmentError("Die ausgewählten Gesichter gehören nicht mehr zu dieser Gruppe.")
        if not matching_ids:
            raise LookupError("No selected faces belong to this cluster")
        affected_person_ids = _persons_of_faces(cur, matching_ids)
        cur.execute(
            f"""
            UPDATE face
            SET cluster_id = NULL, review_status = ?
            WHERE cluster_id = ? AND id IN ({placeholders})
            """,
            (FACE_REVIEW_STATUS_ACTIVE, cluster_id, *normalized_face_ids),
        )
        _recluster_active_faces_into_inbox(cur, matching_ids, excluded_cluster_ids={cluster_id})
        _delete_empty_clusters(cur)
        mark_persons_dirty_for_recluster(cur, affected_person_ids)
    invalidate_image_query_cache()
    return len(matching_ids)


def create_cluster_from_faces(face_ids, *, expected_faces=None):
    """Create a fresh dedicated cluster from selected faces."""
    normalized_face_ids = _normalize_face_ids(face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        face_rows = _face_assignment_rows(cur, normalized_face_ids, expected_faces)
        cluster_id = _create_cluster_for_faces(cur, normalized_face_ids)
        clear_unnamed_pair_separations(cur, normalized_face_ids)
        _delete_empty_clusters(cur)
        mark_persons_dirty_for_recluster(cur, {row["person_id"] for row in face_rows})
    invalidate_image_query_cache()
    return cluster_id


class StaleFaceAssignmentError(ValueError):
    """The selected faces have changed since the user inspected them."""


_UNGUARDED_ASSIGNMENT_TARGET = object()


def _face_assignment_rows(
    cur, face_ids, expected_faces, expected_source_person_id=None, *, expected_review_metadata=None,
):
    face_rows = []
    for batch in _id_batches(face_ids):
        placeholders = ",".join("?" for _ in batch)
        face_rows.extend(cur.execute(
            f"""SELECT f.id, f.cluster_id, f.review_status, c.id AS existing_cluster_id,
                       c.person_id, p.name AS person_name
                FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id
                LEFT JOIN person p ON p.id = c.person_id
                WHERE f.id IN ({placeholders})""",
            batch,
        ).fetchall())
    if expected_faces is not None and expected_faces != {
        row["id"]: (row["cluster_id"], row["review_status"], row["person_name"]) for row in face_rows
    }:
        raise StaleFaceAssignmentError("Die ausgewählten Gesichter wurden geändert. Bitte lade die Auswahl neu.")
    if len(face_rows) != len(face_ids):
        raise LookupError("One or more faces were not found")
    if expected_source_person_id is not None and any(
        row["person_id"] != expected_source_person_id or row["review_status"] != FACE_REVIEW_STATUS_ACTIVE
        for row in face_rows
    ):
        raise StaleFaceAssignmentError("Die ausgewählten Gesichter gehören nicht mehr zu dieser Person.")
    if expected_review_metadata is not None and expected_review_metadata != _face_review_metadata(cur, face_rows):
        raise StaleFaceAssignmentError("Die Prüfinformationen wurden geändert. Bitte lade die Auswahl neu.")
    return face_rows


def _face_review_metadata(cur, face_rows):
    metadata = {}
    if assignment_metadata_available(cur):
        selected = json.dumps([face["id"] for face in face_rows])
        metadata = {row["face_id"]: (row["provenance"], row["trusted_person_id"]) for row in cur.execute("""
            SELECT face_id, provenance, trusted_person_id FROM face_assignment_metadata
            WHERE face_id IN (SELECT value FROM json_each(?))
        """, (selected,))}
    result = {}
    for face in face_rows:
        provenance, trusted_person = metadata.get(face["id"], (None, None))
        origin = "confirmed" if provenance == "accepted" else provenance or "unknown"
        trusted = (trusted_person is not None and trusted_person == face["person_id"]
                   and face["review_status"] == FACE_REVIEW_STATUS_ACTIVE)
        result[face["id"]] = (origin, trusted)
    return result


def _assign_face_selection_to_person(
    cur, face_ids: list[int], person_name: str,
    expected_faces: dict[int, tuple[int | None, str, str | None]] | None = None,
    *, expected_source_person_id=None, expected_target_person_id=_UNGUARDED_ASSIGNMENT_TARGET,
    reject_source=False, expected_review_metadata=None,
) -> int:
    """Assign exactly the supplied IDs while holding the SQLite write slot."""
    face_rows = _face_assignment_rows(
        cur, face_ids, expected_faces, expected_source_person_id, expected_review_metadata=expected_review_metadata,
    )

    source_cluster_id = face_rows[0]["existing_cluster_id"]
    previous_person_ids = {row["person_id"] for row in face_rows}
    if expected_target_person_id is _UNGUARDED_ASSIGNMENT_TARGET:
        person_id = _resolve_person_id(cur, person_name)
    else:
        name = person_name.strip()
        target = cur.execute("SELECT id, name FROM person WHERE person_name_key(name) = ?",
                             (normalize_person_name_key(name),)).fetchone()
        if target is None and expected_target_person_id is None:
            person_id = _resolve_person_id(cur, name)
        elif target is not None and target["id"] == expected_target_person_id and target["name"] == name:
            person_id = target["id"]
        else:
            raise StaleFaceAssignmentError("Das Zuordnungsziel hat sich geändert. Prüfe den Namen und die Person erneut.")
    same_active_cluster = source_cluster_id is not None and all(
        row["cluster_id"] == source_cluster_id and row["review_status"] == FACE_REVIEW_STATUS_ACTIVE
        for row in face_rows
    )
    if same_active_cluster and cur.execute(
        "SELECT COUNT(*) FROM face WHERE cluster_id = ?", (source_cluster_id,),
    ).fetchone()[0] == len(face_ids):
        cur.execute("UPDATE cluster SET person_id = ? WHERE id = ?", (person_id, source_cluster_id))
        assigned_cluster_id = int(source_cluster_id)
    else:
        assigned_cluster_id = _create_cluster_for_faces(cur, face_ids, person_id=person_id)

    record_assignment_provenance(cur, face_ids, "manual")
    clear_person_rejection(cur, face_ids, person_id)
    if reject_source and expected_source_person_id is not None and expected_source_person_id != person_id:
        record_person_rejection(cur, face_ids, expected_source_person_id)

    mark_persons_dirty_for_recluster(cur, [*previous_person_ids, person_id])
    return assigned_cluster_id


def assign_faces_to_person(
    face_ids, person_name: str, *, expected_faces: dict[int, tuple[int | None, str, str | None]] | None = None,
    record_history: bool = False, expected_source_person_id=None,
    expected_target_person_id=_UNGUARDED_ASSIGNMENT_TARGET, reject_source=False, expected_review_metadata=None,
    validate=None,
):
    """Assign selected faces directly to a person via a dedicated cluster."""
    normalized_face_ids = _normalize_face_ids(face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate(cur)
        def mutate():
            cluster_id = _assign_face_selection_to_person(
                cur, normalized_face_ids, person_name, expected_faces, expected_source_person_id=expected_source_person_id,
                expected_target_person_id=expected_target_person_id, reject_source=reject_source,
                expected_review_metadata=expected_review_metadata,
            )
            _delete_empty_clusters(cur)
            return cluster_id

        result = record_face_action(cur, normalized_face_ids, "assign_person", mutate) if record_history else mutate()
    invalidate_image_query_cache()
    return result


def mark_faces_with_review_status(
    face_ids, review_status: str, *,
    expected_faces: dict[int, tuple[int | None, str, str | None]] | None = None, record_history: bool = False,
    expected_source_person_id=None, reject_source=False, expected_review_metadata=None, validate=None,
):
    """Move selected faces into one explicit hidden review status."""
    normalized_face_ids = _normalize_face_ids(face_ids)
    normalized_status = normalize_face_review_status(review_status)
    if normalized_status == FACE_REVIEW_STATUS_ACTIVE:
        raise ValueError("Active faces should be restored with restore_faces_to_manual_review")
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate(cur)

        def mutate():
            if expected_faces is not None or expected_source_person_id is not None or expected_review_metadata is not None:
                _face_assignment_rows(
                    cur, normalized_face_ids, expected_faces, expected_source_person_id,
                    expected_review_metadata=expected_review_metadata,
                )
            affected_person_ids = _persons_of_faces(cur, normalized_face_ids)
            _move_faces_to_hidden_review_status(cur, normalized_face_ids, normalized_status)
            if reject_source and expected_source_person_id is not None:
                record_person_rejection(cur, normalized_face_ids, expected_source_person_id)
            count = cur.execute("""
                SELECT COUNT(*) FROM face
                WHERE id IN (SELECT value FROM json_each(?)) AND review_status = ?
            """, (json.dumps(normalized_face_ids), normalized_status)).fetchone()[0]
            if not count:
                raise LookupError("No faces were updated")
            _delete_empty_clusters(cur)
            mark_persons_dirty_for_recluster(cur, affected_person_ids)
            return count

        action = "mark_unknown_person" if normalized_status == FACE_REVIEW_STATUS_UNKNOWN_PERSON else "mark_not_face"
        result = record_face_action(cur, normalized_face_ids, action, mutate) if record_history else mutate()
    invalidate_image_query_cache()
    return result


def restore_faces_to_manual_review(
    face_ids, *, expected_faces=None, expected_source_person_id=None, reject_source=False, record_history=False,
    expected_review_metadata=None, validate=None,
):
    """Restore selected faces to the visible manual review queue."""
    normalized_face_ids = _normalize_face_ids(face_ids)
    selected = json.dumps(normalized_face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate(cur)
        def mutate():
            if expected_faces is not None or expected_source_person_id is not None or expected_review_metadata is not None:
                _face_assignment_rows(
                    cur, normalized_face_ids, expected_faces, expected_source_person_id,
                    expected_review_metadata=expected_review_metadata,
                )
            affected_person_ids = _persons_of_faces(cur, normalized_face_ids)
            cur.execute(
                """UPDATE face SET cluster_id = NULL, review_status = ?
                   WHERE id IN (SELECT value FROM json_each(?))""",
                (FACE_REVIEW_STATUS_ACTIVE, selected),
            )
            restored_count = int(cur.rowcount)
            if restored_count == 0:
                raise LookupError("No faces were updated")
            if reject_source and expected_source_person_id is not None:
                record_person_rejection(cur, normalized_face_ids, expected_source_person_id)
            _recluster_active_faces_into_inbox(cur, normalized_face_ids)
            _delete_empty_clusters(cur)
            mark_persons_dirty_for_recluster(cur, affected_person_ids)
            return restored_count

        result = record_face_action(cur, normalized_face_ids, "move_to_unnamed", mutate) if record_history else mutate()
    invalidate_image_query_cache()
    return result


def move_faces_to_unnamed(
    face_ids, person_id, *, expected_faces=None, reject_previous=False, record_history=True,
    expected_review_metadata=None, validate=None,
):
    """Move active faces in a single person's scope across any of their groups."""
    if not _valid_proposal_id(person_id):
        raise ValueError("Wähle eine gültige Person aus.")
    result = restore_faces_to_manual_review(
        face_ids, expected_faces=expected_faces, expected_source_person_id=person_id,
        reject_source=reject_previous, record_history=record_history, expected_review_metadata=expected_review_metadata,
        validate=validate,
    )
    return result if record_history else (result, None)


def set_trusted_assignment_examples(
    face_ids, person_id, *, trusted=True, expected_faces=None, record_history=True, expected_review_metadata=None, validate=None,
):
    """Confirm or remove trusted references among a person's current assignments."""
    if not _valid_proposal_id(person_id):
        raise ValueError("Wähle eine gültige Person aus.")
    selected = _normalize_face_ids(face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate(cur)
        _face_assignment_rows(cur, selected, expected_faces, person_id, expected_review_metadata=expected_review_metadata)

        def mutate():
            set_trusted_person(cur, selected, person_id, trusted)
            return len(selected)

        action = "trust_example" if trusted else "untrust_example"
        return record_face_action(cur, selected, action, mutate) if record_history else (mutate(), None)


def reject_face_person_assignments(
    face_ids, person_id, *, expected_faces=None, record_history=True, expected_review_metadata=None,
):
    """Exclude specific faces from future proposals for one existing person."""
    if not _valid_proposal_id(person_id):
        raise ValueError("Wähle eine gültige Person aus.")
    selected = _normalize_face_ids(face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        _face_assignment_rows(cur, selected, expected_faces, expected_review_metadata=expected_review_metadata)
        if cur.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
            raise LookupError(f"Person {person_id} not found")

        def mutate():
            record_person_rejection(cur, selected, person_id)
            return len(selected)

        return record_face_action(cur, selected, "reject_person", mutate) if record_history else (mutate(), None)


def repair_active_inbox_faces(
    progress_callback=None, cancel_token=None, work_slot=None, observe=lambda _phase, _seconds: None,
    stage_callback=None,
) -> int:
    """Recluster active legacy faces still lacking assignments using a validated plan."""
    with closing(get_conn()) as conn:
        conn.isolation_level = None
        cur = conn.cursor()
        filename = cur.execute("PRAGMA database_list").fetchone()["file"]
        identity = _recluster_database_identity(filename)
        capture_projection, image_join = _recluster_capture_projection(cur)
        for _ in range(3):
            if _recluster_cancelled(cancel_token):
                return 0
            if stage_callback is not None:
                stage_callback("processing")
            with _recluster_snapshot(cur) as version:
                face_ids = [row[0] for row in cur.execute("""
                    SELECT id FROM face WHERE review_status = ? AND cluster_id IS NULL ORDER BY id
                """, (FACE_REVIEW_STATUS_ACTIVE,))]
                if not face_ids:
                    return 0
                _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, face_ids)
                targets = _load_recluster_target_rows(cur, capture_projection, image_join)
                candidates = _load_recluster_candidates(cur, (), capture_projection, image_join)
                profile = get_clustering_profile(cur)

            def report_progress(processed, total):
                _check_recluster_computation(cancel_token)
                if progress_callback is not None and len(face_ids) > 1:
                    progress_callback(min(processed, len(face_ids) - 1), len(face_ids))
                if stage_callback is not None and processed >= total:
                    stage_callback("refining")

            try:
                partition, existing_cluster_ids = _plan_with_recluster_slot(
                    _plan_incremental_inbox_clusters, targets, candidates, profile, report_progress,
                    work_slot=work_slot, cancel_token=cancel_token,
                )
            except _ReclusterInterrupted:
                return 0
            finally:
                del targets, candidates
            if _recluster_cancelled(cancel_token):
                return 0

            if stage_callback is not None:
                stage_callback("saving")
            waiting_since = monotonic()
            cur.execute("BEGIN IMMEDIATE")
            observe("writer_wait", monotonic() - waiting_since)
            try:
                if cancel_token is not None and cancel_token.is_set():
                    cur.execute("ROLLBACK")
                    return 0
                if _recluster_database_identity(filename) != identity:
                    raise RuntimeError("Die Bibliothek wurde während der Gruppierung gewechselt.")
                if cur.execute("PRAGMA main.data_version").fetchone()[0] != version:
                    cur.execute("ROLLBACK")
                    continue
                _apply_inbox_partition(
                    cur, face_ids, partition, enforce_separations=True, existing_cluster_ids=existing_cluster_ids,
                )
                _delete_empty_clusters(cur)
                committing_since = monotonic()
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            observe("commit", monotonic() - committing_since)
            observe("write_transaction", monotonic() - waiting_since)
            invalidate_image_query_cache()
            if progress_callback is not None:
                progress_callback(len(face_ids), len(face_ids))
            return len(face_ids)

    raise RuntimeError("Die Gesichtsgruppen werden gerade geändert. Starte die Gruppierung erneut.")


def recluster_unassigned_faces(progress_callback=None) -> int:
    """Completely rebuild every active, person-unassigned face cluster.

    This is deliberately not an incremental repair: all matching faces are
    detached first, every now-empty legacy cluster is deleted, and clustering
    restarts from an empty inbox index. Person-owned and hidden-review faces
    remain protected and are never included in the rebuild.
    """
    conn = get_conn()
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT f.id
        FROM face f
        LEFT JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ?
          AND (
            f.cluster_id IS NULL
            OR c.person_id IS NULL
          )
        ORDER BY f.id ASC
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    face_ids = [int(row["id"]) for row in rows]
    if not face_ids:
        conn.close()
        return 0

    _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, face_ids)
    cur.execute(
        f"""
        UPDATE face
        SET cluster_id = NULL, review_status = ?
        WHERE id IN (SELECT id FROM {_RECLUSTER_FACE_IDS_TABLE})
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    )
    _delete_empty_clusters(cur)
    reclustered_count = _recluster_active_faces_into_inbox(
        cur,
        face_ids,
        progress_callback=progress_callback,
        fresh=True,
    )
    _delete_empty_clusters(cur)
    refresh_review_suggestions(cur)
    conn.commit()
    conn.close()
    invalidate_image_query_cache()
    return reclustered_count


def _load_recluster_group_face_ids(cur, person_id: int | None) -> list[int]:
    """Read the current members of one rebuild group inside the transaction."""
    if person_id is None:
        rows = cur.execute(
            """
            SELECT f.id
            FROM face f
            LEFT JOIN cluster c ON c.id = f.cluster_id
            WHERE f.review_status = ?
              AND (f.cluster_id IS NULL OR c.person_id IS NULL)
            ORDER BY f.id ASC
            """,
            (FACE_REVIEW_STATUS_ACTIVE,),
        ).fetchall()
    else:
        rows = cur.execute(
            """
            SELECT f.id
            FROM face f
            JOIN cluster c ON c.id = f.cluster_id
            WHERE f.review_status = ?
              AND c.person_id = ?
            ORDER BY f.id ASC
            """,
            (FACE_REVIEW_STATUS_ACTIVE, int(person_id)),
        ).fetchall()
    return [int(row["id"]) for row in rows]


def _resolve_recluster_groups(cur, scoped: bool) -> list[int | None]:
    """Decide which groups to rebuild, persons first and the pool last."""
    if scoped:
        person_ids, include_unassigned = _load_dirty_recluster_scope(cur)
        existing = {
            int(row["id"]) for row in cur.execute("SELECT id FROM person").fetchall()
        }
        groups: list[int | None] = sorted(person_ids & existing)
        if include_unassigned:
            groups.append(None)
        return groups

    rows = cur.execute(
        """
        SELECT DISTINCT c.person_id AS person_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ? AND c.person_id IS NOT NULL
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    return sorted(int(row["person_id"]) for row in rows) + [None]


class _ReclusterInterrupted(Exception):
    """Stop computing an uncommitted group at a cooperative checkpoint."""


class _ReclusterPaused(Exception):
    """Release the compute slot while pausing an uncommitted plan."""


def _recluster_cancelled(cancel_token) -> bool:
    if cancel_token is None:
        return False
    wait_if_paused = getattr(cancel_token, "wait_if_paused", None)
    if callable(wait_if_paused) and wait_if_paused():
        return True
    return cancel_token.is_set()


def _check_recluster_computation(cancel_token):
    if cancel_token is not None and cancel_token.is_set():
        raise _ReclusterInterrupted()
    if getattr(cancel_token, "paused", False):
        raise _ReclusterPaused()


def _plan_with_recluster_slot(compute, *args, work_slot, cancel_token):
    while not _recluster_cancelled(cancel_token):
        with (work_slot() if work_slot is not None else nullcontext(True)) as granted:
            if granted:
                try:
                    return compute(*args)
                except _ReclusterPaused:
                    continue
        wait = getattr(cancel_token, "wait", sleep)
        wait(0.1)
    raise _ReclusterInterrupted()


@contextmanager
def _recluster_snapshot(cur):
    cur.execute("BEGIN")
    try:
        # Capture before reading the group. A concurrent commit before the
        # first row is read can cause a harmless retry, never a stale commit.
        yield cur.execute("PRAGMA main.data_version").fetchone()[0]
        cur.execute("COMMIT")
    except Exception:
        cur.execute("ROLLBACK")
        raise


def _recluster_database_identity(filename: str) -> tuple[int, int] | None:
    if filename:
        info = os.stat(filename)
        return info.st_dev, info.st_ino
    return None


def _read_recluster_group(cur, person_id, capture_projection, image_join):
    """Read only one group's clustering inputs; do no main-database writes."""
    with _recluster_snapshot(cur) as version:
        face_ids = _load_recluster_group_face_ids(cur, person_id)
        if not face_ids:
            return version, face_ids, [], None
        _replace_recluster_temp_ids(cur, _RECLUSTER_FACE_IDS_TABLE, face_ids)
        rows = _load_recluster_target_rows(cur, capture_projection, image_join, unclaimed_only=False)
        return version, face_ids, rows, get_clustering_profile(cur)


def _write_recluster_group(cur, person_id, face_ids, partition, *, history_watch_enabled):
    """Apply a validated partition and keep the group's evidence intact."""
    if face_ids:
        with (pause_face_action_watch(cur, enabled=history_watch_enabled),
              preserve_metadata_during_regrouping(cur)):
            # Every face was checked together with the rest of the snapshot.
            # Write the final membership in one pass so it never needs detaching.
            _apply_inbox_partition(
                cur, face_ids, partition, enforce_separations=person_id is None,
                person_id=person_id, only_unclaimed=False,
            )
    _clear_dirty_recluster_person(cur, person_id)


def recluster_all_active_faces(
    progress_callback=None,
    cancel_token=None,
    scoped: bool = False,
    commit_callback=None,
    work_slot=None,
    observe=lambda _phase, _seconds: None,
    stage_callback=None,
    finalize_pending: bool = False,
) -> int:
    """Rebuild each person's subclusters and the unassigned pool independently.

    Read the members, capture evidence and profile in a consistent snapshot,
    release it when computing their partition, then revalidate before taking
    ownership of any face. A cancelled or stale group retains its old clusters
    and dirty marker. Committed groups remain safe cancellation boundaries.
    An optional work_slot grants CPU capacity while planning groups and suggestions.
    A resumed recipe may have committed every group but still need finalization.
    """
    def plan(compute, *args):
        return _plan_with_recluster_slot(compute, *args, work_slot=work_slot, cancel_token=cancel_token)

    def stage(name):
        if stage_callback is not None:
            stage_callback(name)

    conn = get_conn()
    conn.isolation_level = None
    cur = conn.cursor()
    completed_faces = 0
    finalize = False
    try:
        filename = cur.execute("PRAGMA database_list").fetchone()["file"]
        identity = _recluster_database_identity(filename)
        history_watch_enabled = face_action_watch_available(cur)
        capture_projection, image_join = _recluster_capture_projection(cur)
        with _recluster_snapshot(cur):
            groups = _resolve_recluster_groups(cur, scoped)
            group_counts = _count_recluster_group_faces(cur, scoped)
        total_faces = sum(group_counts.values())
        reported_faces = 0
        interrupted = False
        conflicted = False
        if progress_callback is not None:
            progress_callback(0, total_faces)

        def check_database_identity():
            if _recluster_database_identity(filename) != identity:
                raise RuntimeError("Die Bibliothek wurde während der Gruppierung gewechselt.")

        previous_group_plan = None

        def plan_group(person_id):
            nonlocal total_faces, reported_faces, previous_group_plan
            stage("processing")
            check_database_identity()
            version, face_ids, rows, profile = _read_recluster_group(
                cur, person_id, capture_projection, image_join,
            )
            previous_total = total_faces
            total_faces += len(face_ids) - group_counts.get(person_id, 0)
            group_counts[person_id] = len(face_ids)
            if progress_callback is not None and (total_faces != previous_total or reported_faces != completed_faces):
                reported_faces = completed_faces
                progress_callback(reported_faces, total_faces)

            def group_progress(processed: int, _group_total: int) -> None:
                nonlocal reported_faces
                _check_recluster_computation(cancel_token)
                progress = completed_faces + min(processed, len(face_ids) - 1)
                if progress_callback is not None and progress > reported_faces:
                    reported_faces = progress
                    progress_callback(progress, total_faces)

            _check_recluster_computation(cancel_token)
            if previous_group_plan is not None and (face_ids, rows, profile) == previous_group_plan[:3]:
                # A database-wide version change can be unrelated to this
                # group. The newly read version still gates publication.
                partition = previous_group_plan[3]
            else:
                previous_group_plan = None
                started = monotonic()
                partition = _plan_fresh_inbox_clusters(
                    rows, profile, group_progress, stage,
                    lambda: _check_recluster_computation(cancel_token),
                ) if rows else None
                observe("plan", monotonic() - started)
            previous_group_plan = face_ids, rows, profile, partition
            return version, face_ids, partition

        for person_id in groups:
            previous_group_plan = None
            # Retry a transient conflict with a fresh snapshot. A sustained
            # conflict must not be reported as a successful full rebuild.
            for attempt in range(3):
                if _recluster_cancelled(cancel_token):
                    interrupted = True
                    break
                try:
                    # Read only after admission. The group may have changed
                    # while the worker was waiting for several review writes.
                    version, face_ids, partition = plan(plan_group, person_id)
                except _ReclusterInterrupted:
                    interrupted = True
                    break
                if _recluster_cancelled(cancel_token):
                    interrupted = True
                    break

                if face_ids:
                    stage("saving")
                waiting_since = monotonic()
                cur.execute("BEGIN IMMEDIATE")
                writing_since = monotonic()
                observe("writer_wait", writing_since - waiting_since)
                try:
                    check_database_identity()
                    if cancel_token is not None and cancel_token.is_set():
                        cur.execute("ROLLBACK")
                        interrupted = True
                        break
                    latest_version = cur.execute("PRAGMA main.data_version").fetchone()[0]
                    if latest_version != version:
                        if attempt < 2:
                            cur.execute("ROLLBACK")
                            continue
                        # Full passes may not have had a dirty marker yet.
                        mark_persons_dirty_for_recluster(
                            cur, [person_id], include_unassigned=person_id is None,
                        )
                        cur.execute("COMMIT")
                        conflicted = True
                        break
                    _write_recluster_group(
                        cur, person_id, face_ids, partition, history_watch_enabled=history_watch_enabled,
                    )
                    committing_since = monotonic()
                    cur.execute("COMMIT")
                    observe("commit", monotonic() - committing_since)
                    observe("write_transaction", monotonic() - writing_since)
                except Exception:
                    cur.execute("ROLLBACK")
                    raise

                completed_faces += len(face_ids)
                if face_ids and progress_callback is not None:
                    reported_faces = completed_faces
                    progress_callback(reported_faces, total_faces)
                if face_ids and commit_callback is not None:
                    try:
                        commit_callback(completed_faces, total_faces)
                    except Exception:  # pragma: no cover - UI notification is optional
                        logger.exception("Recluster commit notification failed")
                break

            if interrupted or conflicted:
                break

        # A retry after the last group may have no faces left but still need
        # to clean clusters and rebuild suggestions before marking the recipe.
        finalize = (
            not (interrupted or conflicted)
            and (completed_faces > 0 or finalize_pending)
            and not _recluster_cancelled(cancel_token)
        )
        if finalize:
            stage("finalizing")
        if completed_faces or finalize:
            cur.execute("BEGIN IMMEDIATE")
            try:
                check_database_identity()
                _delete_empty_clusters(cur)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
        if finalize:
            # Suggestions are derived from the completed groups. A conflicting
            # suggestion snapshot may be dropped without undoing those groups.
            def plan_suggestions():
                check_database_identity()
                with _recluster_snapshot(cur) as version:
                    inputs = _read_review_suggestion_inputs(cur)
                if inputs is None:
                    return version, None
                return version, _plan_review_suggestions(inputs, lambda: _check_recluster_computation(cancel_token))

            suggestions_finalized = False
            for _ in range(3):
                if _recluster_cancelled(cancel_token):
                    break
                try:
                    version, suggestions = plan(plan_suggestions)
                except _ReclusterInterrupted:
                    break
                if suggestions is None:
                    suggestions_finalized = True
                    break
                if _recluster_cancelled(cancel_token):
                    break
                waiting_since = monotonic()
                cur.execute("BEGIN IMMEDIATE")
                observe("writer_wait", monotonic() - waiting_since)
                try:
                    if cancel_token is not None and cancel_token.is_set():
                        raise _ReclusterInterrupted()
                    check_database_identity()
                    if cur.execute("PRAGMA main.data_version").fetchone()[0] != version:
                        cur.execute("ROLLBACK")
                        continue
                    _write_review_suggestions(cur, suggestions)
                    committing_since = monotonic()
                    cur.execute("COMMIT")
                except _ReclusterInterrupted:
                    cur.execute("ROLLBACK")
                    break
                except Exception:
                    cur.execute("ROLLBACK")
                    raise
                observe("commit", monotonic() - committing_since)
                observe("write_transaction", monotonic() - waiting_since)
                suggestions_finalized = True
                break
            else:
                logger.debug("Review suggestion refresh deferred after concurrent library changes")
            if finalize_pending and suggestions_finalized and not _recluster_cancelled(cancel_token):
                cur.execute("BEGIN IMMEDIATE")
                try:
                    check_database_identity()
                    if _clustering_recipe_state(cur) == "pending" and not _count_recluster_group_faces(cur, scoped=True):
                        _write_clustering_recipe_state(conn, "finalized")
                    cur.execute("COMMIT")
                except Exception:
                    cur.execute("ROLLBACK")
                    raise
    finally:
        conn.close()
        if completed_faces or finalize:
            invalidate_image_query_cache()

    if conflicted:
        raise RuntimeError("Die Gesichtsgruppen werden gerade geändert. Starte die Gruppierung erneut.")
    return completed_faces


def list_persons():
    """List known people alphabetically.

    Returns:
        Person identifier and name dictionaries.
    """
    return app_cache.get_or_set(
        ("person_list",),
        _load_persons,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_PERSONS},
    )


_PERSON_NAME_COLUMNS = "id, name, first_name, last_name, nickname, name_needs_review"


def _person_name_item(row, labels) -> dict:
    item = dict(row)
    item["name_needs_review"] = bool(item.get("name_needs_review"))
    item["label"] = labels.get(item["id"], item["name"])
    return item


def _load_person_name_rows() -> list[dict]:
    with closing(get_conn()) as conn:
        rows = conn.execute(
            f"SELECT {_PERSON_NAME_COLUMNS} FROM person ORDER BY name COLLATE NOCASE, id"
        ).fetchall()
    return [dict(row) for row in rows]


def _load_persons():
    """Load known people with their parts and library-wide unique labels."""
    people = _load_person_name_rows()
    labels = compute_person_labels(people)
    return [_person_name_item(person, labels) for person in people]


def person_labels() -> dict[int, str]:
    """Return the library-wide display label of every person by id."""
    return app_cache.get_or_set(
        ("person_labels",),
        lambda: compute_person_labels(_load_person_name_rows()),
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_PERSONS},
    )


def preview_person_names(
    person_id: int | None,
    name_parts: dict,
    name: str | None = None,
) -> dict:
    """Show the label and the labels of other people after a hypothetical edit."""
    people = [dict(person) for person in list_persons()]
    current = next((person for person in people if person["id"] == person_id), None)
    if person_id is not None and current is None:
        raise LookupError(f"Person {person_id} not found")
    if current is None:
        person_id = max((person["id"] for person in people), default=0) + 1
        current = {"id": person_id, "name": "", **{field: None for field in PERSON_NAME_PART_FIELDS}}
        people.append(current)
    edited = {**current, **{field: name_parts[field] for field in PERSON_NAME_PART_FIELDS if field in name_parts}}
    normalized_name = (name or "").strip()
    if normalized_name:
        edited["name"] = normalized_name
    elif not edited["name"]:
        edited["name"] = (
            " ".join(edited[field] for field in ("first_name", "last_name") if edited[field])
            or edited["nickname"] or ""
        )
    before = {person["id"]: person.get("label", person["name"]) for person in people}
    after = compute_person_labels([edited if person["id"] == person_id else person for person in people])
    edited_key = normalize_person_name_key(edited["name"])
    conflict = next(
        (
            {"id": person["id"], "name": person["name"]}
            for person in people
            if person["id"] != person_id and edited_key and normalize_person_name_key(person["name"]) == edited_key
        ),
        None,
    )
    affected = [
        {"id": person["id"], "name": person["name"], "label_before": before[person["id"]],
         "label_after": after[person["id"]]}
        for person in people
        if person["id"] != person_id and before[person["id"]] != after[person["id"]]
    ]
    return {"label": after[person_id], "name_conflict": conflict, "affected": affected}


_PERSON_DIRECTORY_STATS = """
    SELECT p.id, p.name, p.first_name, p.last_name, p.nickname, p.name_needs_review,
           MIN(f.id) AS representative_face_id,
           COUNT(DISTINCT f.image_id) AS photo_count
    FROM directory_people p
    LEFT JOIN cluster c ON c.person_id = p.id
    LEFT JOIN face f ON f.cluster_id = c.id AND f.review_status = ?
        AND EXISTS (SELECT 1 FROM image_location WHERE image_id = f.image_id)
    GROUP BY p.id, p.name
    ORDER BY person_name_sort_key(p.name), person_name_key(p.name), p.id
"""


def list_person_directory(
    search: str = "", limit: int = 24, offset: int = 0, *, needs_review: bool = False,
) -> dict:
    """Return one page of profiles, aggregating faces only for the requested people."""
    tokens = tuple(dict.fromkeys(token for token in (search_key(word) for word in (search or "").split()) if token))
    limit = max(1, min(limit, MAX_PERSON_DIRECTORY_PAGE_SIZE))
    offset = max(0, offset)
    conditions = ["instr(person_search_text(first_name, last_name, nickname, name), ?) > 0" for _ in tokens]
    if needs_review:
        conditions.append("name_needs_review != 0")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    filter_params = list(tokens)

    def load_page():
        labels = person_labels()
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            total = conn.execute(f"SELECT COUNT(*) FROM person {where}", filter_params).fetchone()[0]
            rows = conn.execute(
                f"""WITH directory_people AS (
                        SELECT {_PERSON_NAME_COLUMNS} FROM person {where}
                        ORDER BY person_name_sort_key(name), person_name_key(name), id
                        LIMIT ? OFFSET ?
                    )
                    {_PERSON_DIRECTORY_STATS}""",
                (*filter_params, limit, offset, FACE_REVIEW_STATUS_ACTIVE),
            ).fetchall()
        items = [_person_name_item(row, labels) for row in rows]
        return {
            "items": items, "total": total, "offset": offset, "limit": limit,
            "has_more": offset + len(items) < total,
        }

    return app_cache.get_or_set(
        ("person_directory", tokens, needs_review, limit, offset),
        load_page,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS},
    )


def get_person_directory_entry(person_id: int) -> dict | None:
    """Read one profile using the same portrait and photo scope as the directory."""
    def load_entry():
        labels = person_labels()
        with closing(get_conn()) as conn:
            row = conn.execute(
                f"""WITH directory_people AS (
                        SELECT {_PERSON_NAME_COLUMNS} FROM person WHERE id = ?
                    )
                    {_PERSON_DIRECTORY_STATS}""",
                (person_id, FACE_REVIEW_STATUS_ACTIVE),
            ).fetchone()
        return _person_name_item(row, labels) if row is not None else None

    return app_cache.get_or_set(
        ("person_directory_entry", person_id),
        load_entry,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS},
    )


def list_filename_rename_candidates(
    suffix_format: str | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    limit: int | None = 100,
    offset: int = 0,
):
    """List image locations whose filenames should be updated with person names."""
    suffix_format = suffix_format or get_filename_person_suffix_format()
    block_separator = get_filename_person_block_separator()
    joiner = get_filename_person_joiner()
    name_form = get_filename_person_name_form()
    folders = folders or []
    persons = _normalize_person_filters(persons)
    sort_by = "folder" if sort_by == "folder" else "date"
    sort_direction = "asc" if sort_direction == "asc" else "desc"
    if limit is not None:
        limit = max(1, min(int(limit), MAX_IMAGE_PAGE_SIZE))
    offset = max(0, int(offset))

    cache_key = (
        "filename_rename_candidates",
        suffix_format,
        block_separator,
        joiner,
        name_form,
        tuple(folders),
        tuple(persons),
        sort_by,
        sort_direction,
        limit,
        offset,
    )

    def load_candidates():
        conn = get_conn()
        try:
            if limit is None:
                rows = _fetch_filename_rename_candidate_rows(
                    conn,
                    folders=folders,
                    persons=persons,
                    sort_by=sort_by,
                    sort_direction=sort_direction,
                    limit=None,
                    offset=0,
                )
                candidates = _build_filename_rename_candidates_from_rows(
                    rows,
                    block_separator=block_separator,
                    joiner=joiner,
                    name_form=name_form,
                )
                return candidates, len(candidates)

            scan_size = max(MAX_IMAGE_PAGE_SIZE, limit * 4)
            raw_offset = 0
            collected_candidates = []
            target_size = offset + limit

            while len(collected_candidates) < target_size:
                rows = _fetch_filename_rename_candidate_rows(
                    conn,
                    folders=folders,
                    persons=persons,
                    sort_by=sort_by,
                    sort_direction=sort_direction,
                    limit=scan_size,
                    offset=raw_offset,
                )
                if not rows:
                    break
                collected_candidates.extend(
                    _build_filename_rename_candidates_from_rows(
                        rows,
                        block_separator=block_separator,
                        joiner=joiner,
                        name_form=name_form,
                    )
                )
                raw_offset += scan_size

            total = len(collected_candidates)
            return collected_candidates[offset : offset + limit], total
        finally:
            conn.close()

    return app_cache.get_or_set(
        cache_key,
        load_candidates,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_RENAMES,
            QUERY_CACHE_TAG_IMAGES,
            QUERY_CACHE_TAG_PERSONS,
            QUERY_CACHE_TAG_SETTINGS,
        },
    )


def _filename_rename_location_order(prefix: str, sort_by: str, sort_direction: str):
    """Return the ORDER BY clause for filename rename candidate locations."""
    direction = "ASC" if sort_direction == "asc" else "DESC"
    if sort_by == "folder":
        return (
            f"{prefix}directory COLLATE NOCASE {direction}, "
            f"{prefix}filename COLLATE NOCASE ASC, "
            f"{prefix}path COLLATE NOCASE ASC, "
            f"{prefix}location_id ASC"
        )
    return (
        f"{prefix}created_at IS NULL ASC, "
        f"{prefix}created_at {direction}, "
        f"{prefix}filename COLLATE NOCASE ASC, "
        f"{prefix}path COLLATE NOCASE ASC, "
        f"{prefix}location_id ASC"
    )


def _fetch_filename_rename_candidate_rows(
    conn,
    *,
    folders,
    persons,
    sort_by: str,
    sort_direction: str,
    limit: int | None,
    offset: int,
):
    """Fetch ordered face rows for a slice of image locations."""
    cte, params = _matching_images_cte(folders=folders, persons=persons)
    folder_conditions, folder_params = _descendant_filter(folders)
    folder_scope = f"AND ({' OR '.join(folder_conditions)})" if folder_conditions else ""
    query_params = [*params, *folder_params]
    location_order = _filename_rename_location_order(
        "matching_locations.", sort_by, sort_direction
    )
    if limit is None:
        paging_cte = ""
        from_table = "matching_locations"
    else:
        paging_cte = f"""
        , paged_locations AS (
            SELECT *
            FROM matching_locations
            ORDER BY {location_order}
            LIMIT ? OFFSET ?
        )
        """
        from_table = "paged_locations"
        query_params.extend((limit, offset))

    return conn.execute(
        f"""
        {cte}
        , matching_locations AS (
            SELECT
                location.id AS location_id,
                location.image_id,
                location.path,
                location.directory,
                location.filename,
                location.created_at,
                location.person_name_suffix
            FROM image_location location
            JOIN matching_images
                ON matching_images.image_id = location.image_id
            WHERE EXISTS (
                SELECT 1
                FROM face named_face
                JOIN cluster named_cluster ON named_cluster.id = named_face.cluster_id
                JOIN person named_person ON named_person.id = named_cluster.person_id
                WHERE named_face.image_id = location.image_id
            )
            {folder_scope}
        )
        {paging_cte}
        SELECT
            {from_table}.location_id,
            {from_table}.image_id,
            {from_table}.path,
            {from_table}.directory,
            {from_table}.filename,
            {from_table}.created_at,
            {from_table}.person_name_suffix,
            f.id AS face_id,
            f.bbox_x,
            p.id AS person_id,
            p.name AS person_name,
            p.first_name AS person_first_name,
            p.last_name AS person_last_name,
            p.nickname AS person_nickname
        FROM {from_table}
        JOIN face f ON f.image_id = {from_table}.image_id
        JOIN cluster c ON f.cluster_id = c.id
        JOIN person p ON c.person_id = p.id
        ORDER BY {_filename_rename_location_order(f'{from_table}.', sort_by, sort_direction)}, f.bbox_x ASC, f.id ASC
        """,
        query_params,
    ).fetchall()


def _filename_person_names(location_rows, name_form: str) -> tuple[list[str], list[str]]:
    """Return the written names and the aligned full names for one photo.

    People are deduplicated by id. In the first-name and nickname forms, equal
    forms of different people in the same photo are told apart with the label
    algorithm, limited to this photo and without an abbreviation dot.
    """
    people = {}
    for row in location_rows:
        people.setdefault(row["person_id"], {
            "id": row["person_id"],
            "name": row["person_name"],
            "first_name": row["person_first_name"],
            "last_name": row["person_last_name"],
            "nickname": row["person_nickname"],
        })
    if name_form == "full":
        forms = {person_id: person["name"] for person_id, person in people.items()}
    else:
        forms = compute_person_labels(people.values(), base=LABEL_BASES[name_form], abbreviation_dot=False)
    written, full_names, seen = [], [], set()
    for person_id, person in people.items():
        form = (forms[person_id] or "").strip()
        if not form or form.casefold() in seen:
            continue
        seen.add(form.casefold())
        written.append(form)
        full_names.append((person["name"] or "").strip())
    return written, full_names


def _filename_person_short_names(location_rows) -> list[str]:
    """Return every short form of the photo's people, for older appendices."""
    names = []
    for row in location_rows:
        first_name = row["person_first_name"]
        names.extend((row["person_nickname"], first_name, given_name(first_name)))
    return [name for name in names if name]


def _build_filename_rename_candidates_from_rows(
    rows,
    *,
    block_separator: str,
    joiner: str,
    name_form: str = "full",
    library_names: list[str] | None = None,
):
    """Build rename candidates from ordered face rows.

    ``library_names`` (default: every person's full name) lets the preview
    recognize an older appendix that still names someone no longer tagged.
    """
    if library_names is None:
        library_names = [person["name"] for person in _load_person_name_rows()]
    candidates = []
    grouped_rows = []
    current_location_rows = []
    current_location_id = None
    for row in rows:
        location_id = row["location_id"]
        if current_location_id is None or current_location_id == location_id:
            current_location_rows.append(row)
            current_location_id = location_id
            continue
        grouped_rows.append(current_location_rows)
        current_location_rows = [row]
        current_location_id = location_id
    if current_location_rows:
        grouped_rows.append(current_location_rows)

    filename_limits = {}
    for location_rows in grouped_rows:
        first_row = location_rows[0]
        if not os.path.isfile(filesystem_path(first_row["path"])):
            continue
        directory = first_row["directory"]
        if directory not in filename_limits:
            filename_limits[directory] = _rename_filename_limit(directory)
        written_names, full_names = _filename_person_names(location_rows, name_form)
        short_names = _filename_person_short_names(location_rows)
        preview = build_person_filename_preview(
            first_row["filename"],
            written_names,
            block_separator=block_separator,
            joiner=joiner,
            filename_limit=filename_limits[directory],
            known_names=None if name_form == "full" else full_names,
            stored_suffix=first_row["person_name_suffix"],
            short_names=short_names,
            library_names=library_names,
        )
        if not preview:
            continue
        candidates.append(
            {
                "location_id": first_row["location_id"],
                "image_id": first_row["image_id"],
                "path": first_row["path"],
                "directory": first_row["directory"],
                "created_at": first_row["created_at"],
                "current_filename": preview["current_filename"],
                "proposed_filename": preview["proposed_filename"],
                "proposed_path": os.path.join(
                    first_row["directory"], preview["proposed_filename"]
                ),
                "detected_person_names": preview["detected_person_names"],
                "detected_person_full_names": full_names,
                "current_suffix_person_names": preview["current_suffix_person_names"],
                "person_name_suffix": preview["person_name_suffix"],
                "validation_error": preview["validation_error"],
                "omitted_person_count": preview["omitted_person_count"],
            }
        )
    return candidates


def count_filename_rename_candidates(
    suffix_format: str | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
):
    """Count rename candidates after preview filtering."""
    suffix_format = suffix_format or get_filename_person_suffix_format()
    block_separator = get_filename_person_block_separator()
    joiner = get_filename_person_joiner()
    name_form = get_filename_person_name_form()
    folders = folders or []
    persons = _normalize_person_filters(persons)
    sort_by = "folder" if sort_by == "folder" else "date"
    sort_direction = "asc" if sort_direction == "asc" else "desc"
    cache_key = (
        "filename_rename_candidates_count",
        suffix_format,
        block_separator,
        joiner,
        name_form,
        tuple(folders),
        tuple(persons),
        sort_by,
        sort_direction,
    )
    return app_cache.get_or_set(
        cache_key,
        lambda: list_filename_rename_candidates(
            suffix_format=suffix_format,
            folders=folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=None,
            offset=0,
        )[1],
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_RENAMES,
            QUERY_CACHE_TAG_IMAGES,
            QUERY_CACHE_TAG_PERSONS,
            QUERY_CACHE_TAG_SETTINGS,
        },
    )


def list_filename_rename_candidates_for_paths(
    paths: list[str] | None,
    *,
    suffix_format: str | None = None,
    folders=None,
    persons=None,
):
    """Build rename candidates for specific image paths only."""
    requested_paths = list(dict.fromkeys(path for path in (paths or []) if path))
    if not requested_paths:
        return []

    block_separator = get_filename_person_block_separator()
    joiner = get_filename_person_joiner()
    name_form = get_filename_person_name_form()
    folders = folders or []
    persons = _normalize_person_filters(persons)
    placeholders = ",".join("?" for _ in requested_paths)

    conn = get_conn()
    try:
        cte, params = _matching_images_cte(folders=folders, persons=persons)
        folder_conditions, folder_params = _descendant_filter(folders)
        folder_scope = f"AND ({' OR '.join(folder_conditions)})" if folder_conditions else ""
        rows = conn.execute(
            f"""
            {cte}
            SELECT
                location.id AS location_id,
                location.image_id,
                location.path,
                location.directory,
                location.filename,
                location.created_at,
                location.person_name_suffix,
                f.id AS face_id,
                f.bbox_x,
                p.id AS person_id,
                p.name AS person_name,
                p.first_name AS person_first_name,
                p.last_name AS person_last_name,
                p.nickname AS person_nickname
            FROM image_location location
            JOIN matching_images
                ON matching_images.image_id = location.image_id
            JOIN face f ON f.image_id = location.image_id
            JOIN cluster c ON f.cluster_id = c.id
            JOIN person p ON c.person_id = p.id
            WHERE location.path IN ({placeholders})
            {folder_scope}
            ORDER BY location.path COLLATE NOCASE ASC, location.id ASC, f.bbox_x ASC, f.id ASC
            """,
            [*params, *requested_paths, *folder_params],
        ).fetchall()
    finally:
        conn.close()

    candidates = _build_filename_rename_candidates_from_rows(
        rows,
        block_separator=block_separator,
        joiner=joiner,
        name_form=name_form,
    )
    candidate_by_path = {candidate["path"]: candidate for candidate in candidates}
    return [
        candidate_by_path[path]
        for path in requested_paths
        if path in candidate_by_path
    ]


def list_all_filename_rename_candidates(
    suffix_format: str | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
):
    """Return the complete rename candidate list without pagination."""
    candidates, _ = list_filename_rename_candidates(
        suffix_format=suffix_format,
        folders=folders,
        persons=persons,
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=None,
        offset=0,
    )
    return candidates


def _refresh_canonical_image_location(cur, image_id: int):
    """Keep the legacy canonical image columns aligned with image locations."""
    row = cur.execute(
        """
        SELECT path, directory, filename
        FROM image_location
        WHERE image_id = ?
        ORDER BY path COLLATE NOCASE ASC
        LIMIT 1
        """,
        (image_id,),
    ).fetchone()
    if row:
        cur.execute(
            """
            UPDATE image
            SET path = ?, directory = ?, filename = ?
            WHERE id = ?
            """,
            (row["path"], row["directory"], row["filename"], image_id),
        )


def _selected_rename_candidates(
    selected_paths: list[str] | None = None,
    rename_all: bool = False,
    excluded_paths: list[str] | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
):
    selected_paths = list(dict.fromkeys(selected_paths or []))
    excluded = {path for path in (excluded_paths or []) if path}

    if rename_all:
        candidates = list_all_filename_rename_candidates(
            suffix_format=None,
            folders=folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
        )
        return [
            candidate
            for candidate in candidates
            if candidate["path"] not in excluded
        ]
    return list_filename_rename_candidates_for_paths(
        selected_paths,
        suffix_format=None,
        folders=folders,
        persons=persons,
    )


def _rename_name_key(name: str) -> str:
    if os.name == "nt":
        return name.upper()
    if sys.platform == "darwin":
        return unicodedata.normalize("NFD", name).casefold()
    return name


def _case_only_existing_target(source: str, target: str) -> bool:
    source_name, target_name = os.path.basename(source), os.path.basename(target)
    source_key = unicodedata.normalize("NFD", source_name).casefold()
    target_key = unicodedata.normalize("NFD", target_name).casefold()
    if source_name == target_name or source_key != target_key:
        return False
    try:
        if not os.path.samefile(source, target):
            return False
        # A distinct entry can be a hard link to the same file. It is occupied.
        with os.scandir(os.path.dirname(source)) as entries:
            return not any(entry.name == target_name for entry in entries)
    except OSError:
        return False


def _rename_file_identity(source_stat):
    return (
        source_stat.st_dev, source_stat.st_ino, stat.S_IFMT(source_stat.st_mode),
        source_stat.st_size, source_stat.st_mtime_ns,
    )


def _rename_source_token(source_stat) -> str:
    identity = (*_rename_file_identity(source_stat), source_stat.st_ctime_ns)
    return hashlib.sha256(repr(identity).encode("ascii")).hexdigest()


def _rename_destination(candidate):
    source = candidate["path"]
    filename = candidate["proposed_filename"]
    directory = os.path.dirname(source)
    target = os.path.join(directory, filename)
    error = filename_validation_error(filename, _rename_filename_limit(directory))
    if not error and os.name == "nt":
        extended_units = len(filesystem_path(target).encode("utf-16-le", errors="surrogatepass")) // 2
        if extended_units >= 32767:
            error = "filename_too_long"
    if error:
        return target, error, None
    if source == target:
        return target, "already_matches", None
    source_fs, target_fs = filesystem_path(source), filesystem_path(target)
    try:
        source_stat = os.lstat(source_fs)
    except OSError:
        return target, "missing_source", None
    if stat.S_ISLNK(source_stat.st_mode):
        return target, "source_alias", None
    if not stat.S_ISREG(source_stat.st_mode):
        return target, "missing_source", None
    if os.path.lexists(target_fs) and not _case_only_existing_target(source_fs, target_fs):
        return target, "target_exists", None
    return target, None, source_stat


def _build_location_rename_plan(candidates):
    plan = []
    source_entries = defaultdict(list)
    target_entries = defaultdict(list)
    real_directories = {}
    ready_paths = set()

    def entry_key(path):
        directory = os.path.dirname(path)
        if directory not in real_directories:
            real_directories[directory] = os.path.normcase(os.path.realpath(filesystem_path(directory)))
        return real_directories[directory], _rename_name_key(os.path.basename(path))

    for candidate in candidates:
        source = candidate["path"]
        target, reason, source_stat = _rename_destination(candidate)
        item = {
            "path": source,
            "target_path": target,
            "reason": reason,
            "source_token": _rename_source_token(source_stat) if source_stat is not None else None,
        }
        plan.append(item)
        if reason not in (None, "target_exists"):
            continue
        source_entries[entry_key(source)].append(item)
        target_entries[entry_key(target)].append(item)
        if reason is None:
            ready_paths.add(target)

    for entries in source_entries.values():
        if len(entries) > 1:
            for item in entries:
                item["reason"] = "source_alias"
    for entries in target_entries.values():
        if len(entries) > 1:
            for item in entries:
                if item["reason"] is None:
                    item["reason"] = "batch_target_conflict"

    # A registered but disconnected copy must keep its database path too.
    registered_paths = set()
    if ready_paths:
        image_ids = sorted({candidate["image_id"] for candidate in candidates})
        with closing(get_conn()) as conn:
            for paths in _id_batches(sorted(ready_paths)):
                marks = ",".join("?" for _ in paths)
                rows = conn.execute(f"SELECT path FROM image_location WHERE path IN ({marks})", paths)
                registered_paths.update(row["path"] for row in rows)
            # Renaming a source through one directory alias would otherwise
            # orphan other paths registered for the same photo.
            for batch in _id_batches(image_ids):
                marks = ",".join("?" for _ in batch)
                rows = conn.execute(f"SELECT path FROM image_location WHERE image_id IN ({marks})", batch)
                for row in rows:
                    for item in source_entries.get(entry_key(row["path"]), ()):
                        if item["reason"] is None and item["path"] != row["path"]:
                            item["reason"] = "source_alias"
    for item in plan:
        if item["reason"] is None and item["target_path"] in registered_paths:
            item["reason"] = "target_exists"
        if item["reason"] is not None:
            item["source_token"] = None
    return plan


def preview_image_location_renames(**selection):
    """Inspect the real destinations for the selected batch without renaming files."""
    items = _build_location_rename_plan(_selected_rename_candidates(**selection))
    planned_paths = {item["path"] for item in items}
    if not selection.get("rename_all"):
        for path in dict.fromkeys(selection.get("selected_paths") or []):
            if path not in planned_paths:
                items.append({"path": path, "target_path": None, "reason": "preview_changed", "source_token": None})
    ready = sum(item["reason"] is None for item in items)
    return {"items": items, "ready_count": ready, "skipped_count": len(items) - ready}


@lru_cache(maxsize=1)
def _exclusive_rename_function():
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return None
    if sys.platform == "darwin":
        rename = getattr(libc, "renamex_np", None)
        if rename is not None:
            rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
            return lambda source, target: rename(source, target, 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        rename = getattr(libc, "renameat2", None)
        if rename is not None:
            rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
            return lambda source, target: rename(-100, source, -100, target, 1)  # AT_FDCWD, RENAME_NOREPLACE
    return None


def _rename_noreplace(source: str, target: str):
    """Move on one filesystem using an exclusive destination operation."""
    if os.name == "nt":
        os.rename(source, target)
        return
    exclusive_rename = _exclusive_rename_function()
    if exclusive_rename is not None:
        if exclusive_rename(os.fsencode(source), os.fsencode(target)) == 0:
            return
        error_number = ctypes.get_errno()
        if error_number not in {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}:
            raise OSError(error_number, os.strerror(error_number), target)
    # A link/unlink fallback cannot atomically protect the source from being
    # replaced between those operations. Leave both paths alone in that case.
    raise OSError(errno.EOPNOTSUPP, "Das Dateisystem unterstützt kein sicheres Umbenennen.", target)


class _RenameSourceChanged(OSError):
    """The file moved into staging differs from the approved file."""


class _RenameRecoveryRequired(OSError):
    """The staged file was kept because its original path could not be restored."""

    def __init__(self, path: str):
        self.recovery_path = path
        super().__init__(f"Die Umbenennung ist noch offen. Prüfe den Wiederherstellungspfad {path}.")


@contextmanager
def _rename_operation_lock():
    """Serialize file moves and recovery across processes sharing a library."""
    from ..db.schema import DB_PATH

    fd = os.open(filesystem_path(os.fspath(DB_PATH) + ".rename.lock"),
                 os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Die Umbenennungssperre ist nicht verfügbar.")
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        # Backups may carry the journal, but only the originating installation
        # can authorize recovery writes to the original files.
        os.lseek(fd, 1, os.SEEK_SET)
        key = os.read(fd, 32)
        if len(key) != 32:
            key = os.urandom(32)
            os.lseek(fd, 1, os.SEEK_SET)
            if os.write(fd, key) != len(key):
                raise OSError("Der Wiederherstellungsschlüssel konnte nicht gespeichert werden.")
            os.fsync(fd)
        yield key
    finally:
        os.close(fd)


_RENAME_INTENT_FIELDS = ("location_id", "image_id", "source_path", "target_path", "staging_path", "file_identity")


def _rename_intent_proof(intent, key: bytes) -> bytes:
    fields = [intent[name] for name in _RENAME_INTENT_FIELDS]
    if intent["source_hash"]:
        fields.append(intent["source_hash"])
    return hmac.digest(key, json.dumps(fields).encode(), "sha256")


def _rename_intent_is_local(intent, key: bytes) -> bool:
    proof = intent["proof"]
    return isinstance(proof, bytes) and hmac.compare_digest(proof, _rename_intent_proof(intent, key))


def _move_rename_location(source: str, target: str, source_stat, staging: str):
    # Verify the actual moved file in a private directory before occupying the
    # public target. The two moves also handle case changes on insensitive filesystems.
    staging_dir = os.path.dirname(staging)
    os.mkdir(staging_dir, mode=0o700)
    try:
        _rename_noreplace(source, staging)
        try:
            if _rename_file_identity(os.lstat(staging)) != _rename_file_identity(source_stat):
                raise _RenameSourceChanged()
            _rename_noreplace(staging, target)
        except OSError:
            try:
                _rename_noreplace(staging, source)
            except OSError as exc:
                logger.exception("Could not restore source path; file retained at %s", staging)
                raise _RenameRecoveryRequired(staging) from exc
            raise
    finally:
        try:
            os.rmdir(staging_dir)
        except OSError:
            logger.debug("Rename staging directory retained at %s", staging_dir)


_KEEP_PERSON_NAME_SUFFIX = object()


def _publish_registered_rename(
    intent, destination: str, file_info, person_name_suffix=_KEEP_PERSON_NAME_SUFFIX,
) -> None:
    """Publish a moved file; a new name also records the appended person block."""
    device, inode, size, modified, changed = database_file_identity(file_identity(file_info))
    keep_suffix = person_name_suffix is _KEEP_PERSON_NAME_SUFFIX
    with closing(get_conn()) as conn, conn:
        cur = conn.execute(
            """UPDATE image_location
               SET path = ?, filename = ?, file_size = ?, modified_at_ns = ?,
                   file_device = ?, file_inode = ?, file_changed_at_ns = ?,
                   person_name_suffix = CASE WHEN ? THEN person_name_suffix ELSE ? END
               WHERE id = ? AND image_id = ? AND path = ?""",
            (destination, os.path.basename(destination), size, modified, device, inode, changed,
             int(keep_suffix), None if keep_suffix else person_name_suffix,
             intent["location_id"], intent["image_id"], intent["source_path"]),
        )
        if cur.rowcount == 0:
            raise sqlite3.IntegrityError("Der registrierte Dateipfad wurde geändert.")
        _refresh_canonical_image_location(cur, intent["image_id"])
        cur.execute("DELETE FROM image_rename_intent WHERE location_id = ?", (intent["location_id"],))


def _verified_rename_info(path, identity, source_hash):
    """Verify candidate bytes before blessing a new filesystem identity."""
    try:
        info = os.lstat(filesystem_path(path))
        if _rename_file_identity(info) != identity:
            return None
        source, verified = open_registered_photo(path, source_hash, None)
        with source:
            return verified if _rename_file_identity(verified) == identity else None
    except (FileNotFoundError, RegisteredPhotoChanged):
        return None


def _rename_registered_file(candidate, source: str, target: str, source_stat) -> None:
    source_fs, target_fs = filesystem_path(source), filesystem_path(target)
    stage_directory = os.path.join(os.path.realpath(os.path.dirname(source_fs)), f".face-manager-rename-{uuid4().hex}")
    stage_fs = os.path.join(stage_directory, os.path.basename(source_fs))
    source_identity = _rename_file_identity(source_stat)
    intent = {
        "location_id": candidate["location_id"], "image_id": candidate["image_id"],
        "source_path": source, "target_path": target, "staging_path": stored_path(stage_fs),
        "file_identity": json.dumps(source_identity),
    }
    with _rename_operation_lock() as key:
        with closing(get_conn()) as conn, conn:
            pending = conn.execute(
                """SELECT staging_path FROM image_rename_intent
                   WHERE location_id = ? OR source_path = ? OR target_path = ?""",
                (intent["location_id"], target, target),
            ).fetchone()
            if pending is not None:
                raise _RenameRecoveryRequired(pending["staging_path"])
            registered = conn.execute(
                """SELECT COALESCE(location.content_hash, image.content_hash),
                          location.file_device, location.file_inode, location.file_size,
                          location.modified_at_ns, location.file_changed_at_ns
                   FROM image_location AS location JOIN image ON image.id = location.image_id
                   WHERE location.id = ? AND location.image_id = ? AND location.path = ?""",
                (intent["location_id"], intent["image_id"], source),
            ).fetchone()
            if registered is None:
                raise _RenameSourceChanged()
            content_hash, *expected_identity = registered
            if content_hash or all(value is not None for value in expected_identity):
                try:
                    verified, verified_info = open_registered_photo(source, content_hash, tuple(expected_identity))
                except RegisteredPhotoChanged as exc:
                    raise _RenameSourceChanged() from exc
                with verified:
                    if _rename_file_identity(verified_info) != source_identity:
                        raise _RenameSourceChanged()
            if not content_hash:
                content_hash = calculate_file_hash(source_fs)
                if _rename_source_token(os.lstat(source_fs)) != _rename_source_token(source_stat):
                    raise _RenameSourceChanged()
            intent["source_hash"] = content_hash
            cursor = conn.execute(
                """INSERT INTO image_rename_intent
                   (location_id, image_id, source_path, target_path, staging_path, file_identity, source_hash, proof,
                    person_name_suffix)
                   SELECT id, image_id, ?, ?, ?, ?, ?, ?, ? FROM image_location
                   WHERE id = ? AND image_id = ? AND path = ?""",
                (source, target, intent["staging_path"], intent["file_identity"],
                 content_hash, _rename_intent_proof(intent, key), candidate.get("person_name_suffix"),
                 intent["location_id"], intent["image_id"], source),
            )
            if cursor.rowcount == 0:
                raise _RenameSourceChanged()

        try:
            _move_rename_location(source_fs, target_fs, source_stat, stage_fs)
        except _RenameRecoveryRequired:
            raise
        except OSError:
            with closing(get_conn()) as conn, conn:
                conn.execute("DELETE FROM image_rename_intent WHERE location_id = ?", (intent["location_id"],))
            raise
        try:
            file_info = _verified_rename_info(target, source_identity, content_hash)
            if file_info is None:
                raise OSError("Die Datei wurde beim Umbenennen ausgetauscht.")
            _publish_registered_rename(intent, target, file_info, candidate.get("person_name_suffix"))
        except (sqlite3.DatabaseError, OSError) as exc:
            raise _RenameRecoveryRequired(target) from exc


def list_interrupted_image_renames() -> dict:
    with closing(get_conn()) as conn:
        pending_count = conn.execute("SELECT COUNT(*) FROM image_rename_intent").fetchone()[0]
        pending = conn.execute(
            """SELECT source_path, target_path, staging_path FROM image_rename_intent
               ORDER BY location_id LIMIT 20""",
        )
        quarantined_count = conn.execute("SELECT COUNT(*) FROM image_rename_quarantine").fetchone()[0]
        quarantined = conn.execute(
            """SELECT source_path, target_path, staging_path FROM image_rename_quarantine
               ORDER BY id DESC LIMIT 20""",
        )
        return {"pending_count": pending_count, "pending": [dict(row) for row in pending],
                "quarantined_count": quarantined_count, "quarantined": [dict(row) for row in quarantined]}


def quarantine_restored_rename_intents() -> int:
    """Retain foreign recovery information without locking local photo actions."""
    if not list_interrupted_image_renames()["pending_count"]:
        return 0
    with _rename_operation_lock() as key, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        foreign = [
            row["location_id"] for row in conn.execute("SELECT * FROM image_rename_intent")
            if not _rename_intent_is_local(row, key)
        ]
        conn.executemany(
            """INSERT INTO image_rename_quarantine
               (location_id, image_id, source_path, target_path, staging_path,
                file_identity, source_hash, proof, quarantined_at)
               SELECT location_id, image_id, source_path, target_path, staging_path,
                      file_identity, source_hash, proof, CURRENT_TIMESTAMP
               FROM image_rename_intent WHERE location_id = ?""",
            ((location_id,) for location_id in foreign),
        )
        conn.executemany("DELETE FROM image_rename_intent WHERE location_id = ?",
                         ((location_id,) for location_id in foreign))
    return len(foreign)


def _recover_registered_rename(intent, key: bytes) -> bool:
    if not _rename_intent_is_local(intent, key):
        return False
    identity = tuple(json.loads(intent["file_identity"]))
    if not identity[1]:
        return False
    source, target, staging = (filesystem_path(intent[name]) for name in ("source_path", "target_path", "staging_path"))
    stage_directory = os.path.dirname(staging)
    if (os.path.islink(stage_directory)
            or os.path.normcase(os.path.realpath(os.path.dirname(source))) != os.path.normcase(os.path.dirname(stage_directory))):
        return False

    with closing(get_conn()) as conn:
        source_row = conn.execute(
            """SELECT COALESCE(location.content_hash, image.content_hash)
               FROM image_location AS location JOIN image ON image.id = location.image_id
               WHERE location.id = ? AND location.image_id = ? AND location.path = ?""",
            (intent["location_id"], intent["image_id"], intent["source_path"]),
        ).fetchone()
    if source_row is None:
        return False
    source_hash = intent["source_hash"] or source_row[0]
    if not source_hash:
        return False

    original_info = _verified_rename_info(intent["source_path"], identity, source_hash)
    new_info = _verified_rename_info(intent["target_path"], identity, source_hash)
    if os.path.lexists(staging):
        with_stage = _verified_rename_info(intent["staging_path"], identity, source_hash)
        if with_stage is None or os.path.lexists(source) or new_info is not None:
            return False
        _rename_noreplace(staging, source)
        original_info = _verified_rename_info(intent["source_path"], identity, source_hash)
    if original_info is not None and not (new_info is not None and _case_only_existing_target(target, source)):
        _publish_registered_rename(intent, intent["source_path"], original_info)
    elif new_info is not None:
        # Intents from older versions carry no block; the filename parser takes over.
        suffix = intent["person_name_suffix"] if "person_name_suffix" in intent.keys() else None
        _publish_registered_rename(intent, intent["target_path"], new_info, suffix)
    else:
        return False
    try:
        os.rmdir(stage_directory)
    except OSError:
        pass
    return True


def recover_interrupted_image_renames() -> dict:
    """Resolve intact interrupted moves without touching ambiguous files."""
    resolved_count = 0
    if list_interrupted_image_renames()["pending_count"]:
        with _rename_operation_lock() as key:
            with closing(get_conn()) as conn:
                intents = conn.execute("SELECT * FROM image_rename_intent ORDER BY location_id").fetchall()
            for intent in intents:
                try:
                    resolved_count += int(_recover_registered_rename(intent, key))
                except (OSError, sqlite3.DatabaseError, ValueError):
                    logger.warning("Could not reconcile file rename for location %s", intent["location_id"], exc_info=True)
    if resolved_count:
        invalidate_image_query_cache()
    return {**list_interrupted_image_renames(), "resolved_count": resolved_count}


def rename_image_locations_to_match_people(
    selected_paths: list[str] | None = None,
    rename_all: bool = False,
    excluded_paths: list[str] | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    *,
    confirmed_targets: dict[str, str] | None = None,
    confirmed_source_tokens: dict[str, str] | None = None,
):
    """Apply still-valid, confirmed file renames without replacing any path."""
    candidates = _selected_rename_candidates(
        selected_paths, rename_all, excluded_paths, folders, persons, sort_by, sort_direction,
    )
    plan = _build_location_rename_plan(candidates)

    renamed = []
    skipped = []
    errors = []
    current_paths = {item["path"] for item in plan}
    for path in (confirmed_targets or {}):
        if path not in current_paths:
            skipped.append({"path": path, "reason": "preview_changed"})
    for candidate, item in zip(candidates, plan):
        source_path, target_path = item["path"], item["target_path"]
        reason = item["reason"]
        if confirmed_targets is not None:
            if source_path not in confirmed_targets:
                continue
            if confirmed_targets[source_path] != target_path:
                reason = "preview_changed"
        if reason is None:
            _, reason, source_stat = _rename_destination(candidate)
            if reason is None:
                expected_token = item["source_token"]
                if confirmed_source_tokens is not None:
                    expected_token = confirmed_source_tokens.get(source_path)
                if _rename_source_token(source_stat) != expected_token:
                    reason = "source_changed"
        if reason:
            skipped.append({"path": source_path, "reason": reason})
            continue
        try:
            _rename_registered_file(candidate, source_path, target_path, source_stat)
        except (OSError, sqlite3.DatabaseError) as exc:
            if isinstance(exc, _RenameSourceChanged):
                skipped.append({"path": source_path, "reason": "source_changed"})
                continue
            if isinstance(exc, FileExistsError):
                skipped.append({"path": source_path, "reason": "target_exists"})
                continue
            if isinstance(exc, FileNotFoundError):
                skipped.append({"path": source_path, "reason": "missing_source"})
                continue
            error_number = getattr(exc, "errno", None)
            if error_number == errno.EOPNOTSUPP:
                skipped.append({"path": source_path, "reason": "exclusive_rename_unavailable"})
                continue
            if error_number == errno.ENAMETOOLONG or getattr(exc, "winerror", None) == 206:
                skipped.append({"path": source_path, "reason": "filename_too_long"})
                continue
            logger.exception(
                "Could not rename image from %s to %s",
                source_path,
                target_path,
            )
            failure = {"path": source_path, "reason": str(exc)}
            if isinstance(exc, _RenameRecoveryRequired):
                failure["recovery_path"] = exc.recovery_path
            errors.append(failure)
            continue
        renamed.append(
            {
                "from_path": source_path,
                "to_path": target_path,
                "image_id": candidate["image_id"],
            }
        )

    if renamed:
        invalidate_image_query_cache()

    return {
        "renamed": renamed,
        "skipped": skipped,
        "errors": errors,
        "renamed_count": len(renamed),
        "skipped_count": len(skipped),
        "error_count": len(errors),
    }


def get_person_faces(person_id: int):
    """List faces assigned to a person through clusters.

    Args:
        person_id: Person identifier.

    Returns:
        Face dictionaries assigned to the person.
    """
    return app_cache.get_or_set(
        ("person_faces", int(person_id)),
        lambda: _load_person_faces(person_id),
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_PERSON_FACES,
            QUERY_CACHE_TAG_PERSONS,
            QUERY_CACHE_TAG_CLUSTERS,
            QUERY_CACHE_TAG_IMAGES,
        },
    )


def _load_person_faces(person_id: int):
    """Load faces assigned to a person through clusters."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT
            f.id, f.image_id, i.path AS image_path,
            f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.cluster_id,
            p.name AS person_name, f.review_status
        FROM face f
        JOIN image i ON i.id = f.image_id
        JOIN cluster c ON f.cluster_id = c.id
        JOIN person p ON p.id = c.person_id
        WHERE c.person_id = ?
          AND f.review_status = ?
        """,
        (person_id, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchall()
    conn.close()
    return [_face_row_to_dict(r) for r in rows]
