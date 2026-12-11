"""Clustering profile tuning and whether a person chose the profile.

Auto-tuning derives every threshold from person-assigned faces. A profile a
person set in the settings is recorded as manual, so an automatic run, for
example during a clustering upgrade, keeps it.
"""

import logging
from collections import defaultdict
from contextlib import closing, nullcontext

import numpy as np

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn
from ..models.clustering import tune_distance_threshold
from .comparable_embeddings import comparable_embedding_condition

logger = logging.getLogger("face_manager.clustering_profile")

CLUSTERING_PROFILE_SOURCE_SETTING = "cluster_profile_source"
MANUAL_PROFILE = "manual"
AUTOMATIC_PROFILE = "auto"


def _legacy_settings_profile(threshold: float) -> dict[str, float]:
    """Frozen copy of the profile the settings derived from one threshold.

    Versions before the source was recorded wrote exactly these values when a
    person moved the strictness control; auto-tuning wrote different ones.
    """
    return {
        "cluster_cohesion_threshold": threshold,
        "cluster_person_anchor_threshold": min(0.48, threshold * 0.70),
        "cluster_ambiguity_margin": max(0.055, threshold * 0.09),
        "cluster_support_ratio": 0.80,
        "cluster_outlier_threshold": min(1.0, threshold * 1.12),
    }


def _inferred_source(settings: dict[str, str]) -> str:
    """Classify a profile stored before its source was recorded."""
    if "cluster_distance_threshold" not in settings:
        return AUTOMATIC_PROFILE  # defaults, nobody chose them
    try:
        threshold = min(1.0, max(0.0, float(settings["cluster_distance_threshold"])))
        manual = all(
            abs(float(settings[key]) - value) <= 1e-9
            for key, value in _legacy_settings_profile(threshold).items() if key in settings
        )
    except (TypeError, ValueError):
        return AUTOMATIC_PROFILE
    return MANUAL_PROFILE if manual else AUTOMATIC_PROFILE


def clustering_profile_is_manual(conn=None) -> bool:
    """Return whether a person chose the current clustering profile.

    Every profile write records its source. An older library without that
    record is classified from its stored values, so no migration is needed.
    """
    with closing(get_conn()) if conn is None else nullcontext(conn) as connection:
        settings = {
            row[0]: row[1] for row in connection.execute(
                "SELECT key, value FROM app_settings WHERE key LIKE 'cluster%'"
            ).fetchall()
        }
    source = settings.get(CLUSTERING_PROFILE_SOURCE_SETTING) or _inferred_source(settings)
    return source == MANUAL_PROFILE


def auto_tune_cluster_distance_threshold(*, keep_manual_profile: bool = False) -> dict:
    """Tune the threshold from faces in person-assigned clusters.

    The sample is capped and taken round-robin across people so tuning remains
    responsive and people with large photo collections do not crowd out those
    with only a few assigned faces. With ``keep_manual_profile`` a profile a
    person chose stays unchanged and a ``ValueError`` explains why.
    """
    from .storage import _persist_clustering_profile

    if keep_manual_profile and clustering_profile_is_manual():
        raise ValueError("The clustering profile was chosen manually and is kept.")
    conn = get_conn()
    rows = conn.execute(
        f"""
        SELECT f.embedding, c.person_id, c.id AS cluster_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.embedding IS NOT NULL AND {comparable_embedding_condition()}
          AND c.person_id IS NOT NULL
          AND f.review_status = ?
        ORDER BY c.person_id, f.id
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    stability_rows = conn.execute(
        f"""
        SELECT f.embedding, c.id AS cluster_id
        FROM face f
        JOIN cluster c ON c.id = f.cluster_id
        WHERE f.embedding IS NOT NULL AND {comparable_embedding_condition()}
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
        },
        source=AUTOMATIC_PROFILE,
    )
    result["threshold"] = persisted_profile["neighbor_threshold"]
    result["strictness"] = persisted_profile["strictness"]
    result["profile"] = persisted_profile
    result["precision_priority"] = True
    result["stability_cluster_count"] = len(stable_unknown_radii)
    return result
