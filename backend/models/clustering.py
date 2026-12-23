from hashlib import blake2b
from collections.abc import Callable
from itertools import combinations
from typing import Any, Tuple
import numpy as np
import hnswlib

from ..services.capture_evidence import CaptureEvidence, coordinate_keys, exact_capture_keys, same_capture
from ..services.face_geometry import face_boxes_overlap


_INBOX_NEIGHBORS = 64
_BURST_NEIGHBORS = 256


def _metadata(values, count, name):
    if values is None:
        return (None,) * count
    values = tuple(values)
    if len(values) != count:
        raise ValueError(f"{name} must align with embedding rows")
    return values


def _capture_keys(capture_ids, photos):
    return tuple(
        capture if capture is not None or photo is None else ("photo", photo)
        for capture, photo in zip(_metadata(capture_ids, len(photos), "Capture IDs"), photos)
    )


def _independent_rows(rows, captures, limit):
    selected = []
    for row in rows:
        if any(same_capture(captures[row], captures[prior]) for prior in selected):
            continue
        selected.append(row)
        if len(selected) >= limit:
            break
    return selected


def _has_independent_cross_links(links, captures):
    """Require two close links supported by four distinct captures."""
    return any(
        len(_independent_rows((*first, *second), captures, 4)) == 4
        for index, first in enumerate(links)
        for second in links[index + 1 :]
        if first[0] != second[0] and first[1] != second[1]
    )


def _distinct_boxes(first, second):
    return first is None or second is None or not face_boxes_overlap(first, second, minimum_iou=0.55)


def _photo_keys(photo, capture, box):
    # A near-burst can show a different scene. Only exact pixels or bytes
    # (both include the raw geometry) share the same coordinate space.
    if isinstance(capture, CaptureEvidence) and box is not None and (photo is not None or face_boxes_overlap(box, box)):
        return coordinate_keys(capture, photo)
    return (("image", photo),) if photo is not None else ()


def _first_exact_capture(seen, keys):
    first = not any(key in seen for key in keys)
    seen.update(keys)
    return first


def _exact_crop_representatives(rows, photos, captures, boxes):
    """Map each crop to the first equivalent crop of its exact photo."""
    result = {}
    by_photo = {}
    member_boxes = {}
    for row in rows:
        box = tuple(boxes[row]) if boxes[row] is not None else None
        keys = _photo_keys(photos[row], captures[row], box) if box is not None and face_boxes_overlap(box, box) else ()
        matching = {
            other
            for key in keys
            for other, other_box in by_photo.get(key, {}).items()
            if not _distinct_boxes(box, other_box)
        }
        representative = row
        if len(matching) == 1:
            candidate = matching.pop()
            if all(not _distinct_boxes(box, other) for other in member_boxes[candidate]):
                representative = candidate
        result[row] = representative
        if keys:
            member_boxes.setdefault(representative, set()).add(box)
        for key in keys:
            by_photo.setdefault(key, {}).setdefault(representative, boxes[representative])
    return result


def _directional_margin(distance_threshold):
    # A limited pose/lighting difference may approach the edge of a supported
    # group even when its nearest neighbor and center agree strongly.
    return min(0.14, distance_threshold * 0.28)


def _directional_witnesses(values, rows, limit=8):
    """Keep reference directions at the edge of an appearance group."""
    if len(rows) <= limit:
        return values[rows]
    samples = values[rows]
    selected = [0]
    coverage = samples @ samples[0]
    for _ in range(1, limit):
        next_row = int(np.argmin(coverage))
        if coverage[next_row] >= 1 - 1e-6:
            break
        selected.append(next_row)
        coverage = np.maximum(coverage, samples @ samples[next_row])
    return samples[selected]


def order_embeddings_by_similarity(
    embeddings: np.ndarray,
    stable_ids: np.ndarray | None = None,
) -> np.ndarray:
    """Return a stable nearest-neighbor path through face embeddings.

    The path starts at a peripheral sample and repeatedly follows the nearest
    unvisited neighbor. An HNSW neighbor graph keeps this fast for large
    clusters; exact fallback searches bridge disconnected local regions.
    """
    values = np.asarray(embeddings, dtype=np.float32)
    if values.ndim != 2:
        raise ValueError("Expected a two-dimensional embedding matrix")
    count = values.shape[0]
    if stable_ids is None:
        ids = np.arange(count, dtype=np.int64)
    else:
        ids = np.asarray(stable_ids, dtype=np.int64)
        if ids.shape != (count,):
            raise ValueError("Stable IDs must align with embedding rows")
    if count <= 1:
        return np.arange(count, dtype=int)

    norms = np.linalg.norm(values, axis=1, keepdims=True)
    values = values / (norms + 1e-12)
    centroid = np.mean(values, axis=0)
    centroid /= np.linalg.norm(centroid) + 1e-12
    # Start at the periphery so the path travels through each appearance mode
    # instead of beginning in the middle and immediately choosing a branch.
    start = int(np.lexsort((ids, values @ centroid))[0])

    index = hnswlib.Index(space="cosine", dim=values.shape[1])
    index.init_index(
        max_elements=count,
        ef_construction=min(200, max(50, count)),
        M=16,
        random_seed=17,
    )
    index.set_ef(min(100, count))
    row_ids = np.arange(count)
    index.add_items(values, row_ids)
    neighbor_count = min(32, count)
    neighbor_rows, neighbor_distances = index.knn_query(
        values,
        k=neighbor_count,
    )

    visited = np.zeros(count, dtype=bool)
    order = []
    current = start
    for _ in range(count):
        order.append(current)
        visited[current] = True
        if len(order) == count:
            break

        candidates = [
            (float(distance), int(ids[int(row)]), int(row))
            for row, distance in zip(
                neighbor_rows[current],
                neighbor_distances[current],
            )
            if not visited[int(row)]
        ]
        if candidates:
            current = min(candidates)[2]
            continue

        unvisited = np.flatnonzero(~visited)
        distances = 1.0 - values[unvisited] @ values[current]
        fallback_order = np.lexsort((ids[unvisited], distances))
        current = int(unvisited[int(fallback_order[0])])

    return np.asarray(order, dtype=int)


def consolidate_small_clusters(
    embeddings: np.ndarray,
    cluster_ids: np.ndarray,
    distance_threshold: float,
    *,
    movable_mask: np.ndarray | None = None,
    max_source_size: int = 2,
    min_target_size: int = 3,
    capture_ids=None,
    photo_ids=None,
    boxes=None,
    check_cancelled: Callable[[], None] | None = None,
) -> np.ndarray:
    """Conservatively merge small clusters into well-supported larger ones.

    Incremental clustering is order-dependent: a face processed before its
    natural neighbors may remain a singleton. This second pass examines local
    neighborhoods after the complete batch is available. A small cluster is
    merged only when every movable member selects the same larger cluster,
    multiple neighbors support it, and no similarly good runner-up exists.
    A source spanning multiple captures also needs close links from distinct
    captures on both sides at the configured threshold.
    """
    values = np.asarray(embeddings, dtype=np.float32)
    labels = np.asarray(cluster_ids, dtype=int)
    if values.ndim != 2 or labels.shape != (values.shape[0],):
        raise ValueError("Embeddings and cluster IDs must have matching rows")
    if values.shape[0] < min_target_size + 1:
        return labels.copy()
    if movable_mask is None:
        movable = np.ones(values.shape[0], dtype=bool)
    else:
        movable = np.asarray(movable_mask, dtype=bool)
        if movable.shape != (values.shape[0],):
            raise ValueError("Movable mask must align with embedding rows")

    photos = _metadata(photo_ids, len(values), "Photo IDs")
    captures = _capture_keys(capture_ids, photos)
    boxes = _metadata(boxes, len(values), "Boxes")
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    valid = np.isfinite(norms[:, 0]) & (norms[:, 0] > 1e-12)
    values = np.divide(values, norms, out=np.zeros_like(values), where=valid[:, None])
    groups: dict[int, list[int]] = {}
    for row, cluster_id in enumerate(labels):
        groups.setdefault(int(cluster_id), []).append(row)
    eligible_targets = {
        cluster_id
        for cluster_id, rows in groups.items()
        if len(rows) >= min_target_size
        and len(_independent_rows((row for row in rows if valid[row]), captures, min_target_size)) >= min_target_size
    }
    if not eligible_targets:
        return labels.copy()

    photo_keys = [_photo_keys(photo, capture, box) for photo, capture, box in zip(photos, captures, boxes)]
    sources = []
    for cluster_id, rows in groups.items():
        if check_cancelled is not None:
            check_cancelled()
        if len(rows) > max_source_size or not all(movable[row] and valid[row] for row in rows):
            continue
        if any(
            any(key in photo_keys[other] for key in photo_keys[row]) and _distinct_boxes(boxes[row], boxes[other])
            for row, other in combinations(rows, 2)
        ):
            continue
        sources.append((cluster_id, rows))
    if not sources:
        return labels.copy()

    index = hnswlib.Index(space="cosine", dim=values.shape[1])
    index.init_index(max_elements=values.shape[0], ef_construction=100, M=16)
    index.set_ef(min(100, values.shape[0]))
    row_ids = np.arange(values.shape[0])
    batch_size = 1024
    if check_cancelled is None:
        index.add_items(values, row_ids, num_threads=1)
    else:
        # Keep the same single-threaded insertion order while yielding during
        # the long index build for a large library.
        for start in range(0, len(values), batch_size):
            check_cancelled()
            stop = start + batch_size
            index.add_items(values[start:stop], row_ids[start:stop], num_threads=1)
        check_cancelled()
    neighbor_count = min(16, values.shape[0])
    source_rows = [row for _, rows in sources for row in rows]

    def source_neighbors(neighbor_index):
        for start in range(0, len(source_rows), batch_size):
            if check_cancelled is not None:
                check_cancelled()
            rows = source_rows[start : start + batch_size]
            neighbor_ids, distances = neighbor_index.knn_query(values[rows], k=neighbor_count, num_threads=1)
            yield from zip(neighbor_ids, distances)

    neighbors = source_neighbors(index)

    relaxed_threshold = min(
        1.0,
        distance_threshold + min(0.06, max(0.02, distance_threshold * 0.1)),
    )
    required_margin = max(0.02, distance_threshold * 0.06)
    core_threshold = min(
        1.0,
        distance_threshold
        + max(
            0.04,
            relaxed_threshold - distance_threshold,
            _directional_margin(distance_threshold),
        ),
    )
    witnesses = {
        cluster_id: _directional_witnesses(values, [row for row in groups[cluster_id] if valid[row]])
        for cluster_id in eligible_targets
    }

    target_boxes: dict[int, dict[object, list]] = {cluster_id: {} for cluster_id in eligible_targets}

    def register_boxes(rows, cluster_id):
        known = target_boxes[cluster_id]
        for row in rows:
            for key in photo_keys[row]:
                known.setdefault(key, []).append(boxes[row])

    for cluster_id in eligible_targets:
        register_boxes(groups[cluster_id], cluster_id)

    def compatible(row, cluster_id):
        if np.any(1.0 - witnesses[cluster_id] @ values[row] > core_threshold + 1e-6):
            return False
        known = target_boxes[cluster_id]
        return not any(_distinct_boxes(boxes[row], other) for key in photo_keys[row] for other in known.get(key, ()))

    source_choices: dict[int, int] = {}

    for source_cluster_id, rows in sources:
        if check_cancelled is not None:
            check_cancelled()
        # Consume the complete group's query results even if evidence for a
        # member subsequently rules out this source.
        results = [next(neighbors) for _ in rows]
        member_choices = []
        strict_links = []
        needs_cross_links = len(rows) > 1 and len(_independent_rows(rows, captures, 2)) == 2
        for row_index, (neighbor_ids, neighbor_distances) in zip(rows, results):
            candidate_neighbors: dict[int, list[tuple[int, float]]] = {}
            close_rows: list[int] = []
            for neighbor_id, distance in zip(neighbor_ids, neighbor_distances):
                neighbor_row = int(neighbor_id)
                candidate_cluster_id = int(labels[neighbor_row])
                if (
                    candidate_cluster_id == source_cluster_id
                    or candidate_cluster_id not in eligible_targets
                    or not valid[neighbor_row]
                    or distance > relaxed_threshold
                ):
                    continue
                candidate_neighbors.setdefault(candidate_cluster_id, []).append((neighbor_row, float(distance)))
                close_rows.append(neighbor_row)

            close_neighbors = [labels[row] for row in _independent_rows(close_rows, captures, 5)]

            scored_candidates = []
            for candidate_cluster_id, matches in candidate_neighbors.items():
                if not compatible(row_index, candidate_cluster_id):
                    continue
                independent = _independent_rows((row for row, _ in matches), captures, 3)
                by_row = dict(matches)
                distances = [by_row[row] for row in independent]
                required_support = 2 if distances[0] <= distance_threshold else 3
                if len(distances) < required_support:
                    continue
                score = float(np.mean(distances[: min(3, len(distances))]))
                scored_candidates.append((score, candidate_cluster_id))

            if not scored_candidates or not close_neighbors:
                member_choices = []
                break
            scored_candidates.sort()
            best_score, best_cluster_id = scored_candidates[0]
            support = close_neighbors.count(best_cluster_id)
            if support < 2 or support / len(close_neighbors) < 0.6:
                member_choices = []
                break
            if len(scored_candidates) > 1 and scored_candidates[1][0] - best_score < required_margin:
                member_choices = []
                break
            member_choices.append(best_cluster_id)
            if needs_cross_links:
                strict_links.extend(
                    (row_index, neighbor)
                    for neighbor, distance in candidate_neighbors[best_cluster_id]
                    if distance <= distance_threshold
                )

        if (
            member_choices
            and len(set(member_choices)) == 1
            and (not needs_cross_links or _has_independent_cross_links(strict_links, captures))
        ):
            source_choices[source_cluster_id] = member_choices[0]

    neighbors.close()
    del index
    consolidated = labels.copy()
    for source_cluster_id, target_cluster_id in source_choices.items():
        if check_cancelled is not None:
            check_cancelled()
        rows = groups[source_cluster_id]
        if not all(compatible(row, target_cluster_id) for row in rows):
            continue
        consolidated[rows] = target_cluster_id
        groups[target_cluster_id].extend(rows)
        register_boxes(rows, target_cluster_id)
        witnesses[target_cluster_id] = _directional_witnesses(
            values, [row for row in groups[target_cluster_id] if valid[row]]
        )
    return consolidated


def split_heterogeneous_clusters(
    embeddings: np.ndarray,
    cluster_ids: np.ndarray,
    distance_threshold: float,
    *,
    movable_mask: np.ndarray | None = None,
    outlier_threshold: float | None = None,
    capture_ids=None,
    photo_ids=None,
    boxes=None,
    separate_small_outliers: bool = False,
    check_cancelled: Callable[[], None] | None = None,
) -> np.ndarray:
    """Recursively split rebuilt clusters with a broad, heterogeneous core.

    A maximum radius is much too sensitive to difficult crops, while accepting
    a cluster from its nearest-neighbour chain can join several identities via
    a handful of bridge faces.  The 95th percentile radius is deliberately
    used as the gate: it tolerates isolated pose/quality outliers but detects a
    sizeable second population.  A correct diverse cluster is retained when
    its robust radius fits the configured threshold.
    """
    values = np.asarray(embeddings, dtype=np.float32)
    labels = np.asarray(cluster_ids, dtype=int).copy()
    if values.ndim != 2 or labels.shape != (values.shape[0],):
        raise ValueError("Embeddings and cluster IDs must have matching rows")
    if movable_mask is None:
        movable = np.ones(values.shape[0], dtype=bool)
    else:
        movable = np.asarray(movable_mask, dtype=bool)
        if movable.shape != (values.shape[0],):
            raise ValueError("Movable mask must align with embedding rows")
    if values.shape[0] < 3:
        return labels

    photos = _metadata(photo_ids, len(values), "Photo IDs")
    captures = _capture_keys(capture_ids, photos)
    boxes = _metadata(boxes, len(values), "Boxes")
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    valid = np.isfinite(norms[:, 0]) & (norms[:, 0] > 1e-12)
    values = np.divide(values, norms, out=np.zeros_like(values), where=valid[:, None])
    next_cluster_id = int(np.max(labels)) + 1
    groups: dict[int, list[int]] = {}
    for row, cluster_id in enumerate(labels):
        groups.setdefault(int(cluster_id), []).append(row)
    pending = [np.asarray(group) for cluster_id, group in sorted(groups.items()) if len(group) >= 3]
    while pending:
        if check_cancelled is not None:
            check_cancelled()
        all_rows = pending.pop()
        if all_rows.size < 3 or not np.all(movable[all_rows] & valid[all_rows]):
            continue

        representatives = _exact_crop_representatives(all_rows, photos, captures, boxes)
        representative_ids = np.fromiter(representatives.values(), dtype=int, count=len(all_rows))
        rows = all_rows[all_rows == representative_ids]
        if rows.size < 3:
            continue
        members = values[rows]
        centroid = np.mean(members, axis=0)
        centroid /= np.linalg.norm(centroid) + 1e-12
        parent_distances = 1.0 - members @ centroid
        parent_radius = float(np.quantile(parent_distances, 0.95))
        outlier_limit = (
            float(outlier_threshold) if outlier_threshold is not None else min(1.0, distance_threshold * 1.12)
        )
        if separate_small_outliers and len(rows) >= 12:
            separation = max(outlier_limit, distance_threshold + 0.20)
            minor = rows[parent_distances > separation]
            core = rows[parent_distances <= distance_threshold]
            if (
                1 <= len(minor) <= 2
                and len(core) == len(rows) - len(minor)
                and len(_independent_rows(core, captures, 4)) == 4
            ):
                core_witnesses = _directional_witnesses(values, core)
                coherent_core = np.max(1.0 - values[core] @ core_witnesses.T) <= distance_threshold + 1e-6
                if coherent_core and np.all(1.0 - values[minor] @ values[core].T > separation):
                    labels[all_rows[np.isin(representative_ids, minor)]] = next_cluster_id
                    next_cluster_id += 1
                    if len(minor) == 2:
                        left, right = minor
                        left_copies = all_rows[representative_ids == left]
                        right_copies = all_rows[representative_ids == right]
                        left_boxes = {}
                        for row in left_copies:
                            for key in _photo_keys(photos[row], captures[row], boxes[row]):
                                left_boxes.setdefault(key, []).append(boxes[row])
                        distinct = any(
                            _distinct_boxes(boxes[row], other)
                            for row in right_copies
                            for key in _photo_keys(photos[row], captures[row], boxes[row])
                            for other in left_boxes.get(key, ())
                        )
                        if distinct or 1.0 - values[left] @ values[right] > distance_threshold:
                            labels[right_copies] = next_cluster_id
                            next_cluster_id += 1
                    continue
        broad_outlier_group = int(np.sum(parent_distances > outlier_limit)) >= max(
            3,
            int(np.ceil(rows.size * 0.05)),
        )
        if parent_radius <= distance_threshold and not broad_outlier_group:
            continue

        first_seed = int(np.argmin(members @ centroid))
        second_seed = int(np.argmin(members @ members[first_seed]))
        if first_seed == second_seed:
            continue
        centers = np.vstack([members[first_seed], members[second_seed]])
        assignments = np.zeros(rows.size, dtype=int)
        for _ in range(12):
            next_assignments = np.argmax(members @ centers.T, axis=1)
            if np.array_equal(assignments, next_assignments):
                assignments = next_assignments
                break
            assignments = next_assignments
            if not np.any(assignments == 0) or not np.any(assignments == 1):
                break
            centers = np.vstack([np.mean(members[assignments == index], axis=0) for index in (0, 1)])
            centers /= np.linalg.norm(centers, axis=1, keepdims=True) + 1e-12

        if not np.any(assignments == 0) or not np.any(assignments == 1):
            continue
        if any(len(_independent_rows(rows[assignments == index], captures, 3)) < 3 for index in (0, 1)):
            continue
        center_separation = float(1.0 - centers[0] @ centers[1])
        if center_separation < max(0.04, distance_threshold * 0.12):
            continue
        # Keep the old logical ID for the subgroup containing the earliest row
        # and allocate one fresh ID for the other subgroup.
        retained_group = int(assignments[np.argmin(rows)])
        split_group = 1 - retained_group
        moved = np.isin(representative_ids, rows[assignments == split_group])
        labels[all_rows[moved]] = next_cluster_id
        all_assignments = np.where(moved, split_group, retained_group)
        pending.extend(all_rows[all_assignments == index] for index in (0, 1))
        next_cluster_id += 1

    return labels


def tune_distance_threshold(
    embeddings: np.ndarray,
    person_ids: np.ndarray,
    *,
    cluster_ids: np.ndarray | None = None,
    step: float = 0.01,
) -> dict[str, Any]:
    """Calibrate a cosine-distance threshold from person-assigned faces.

    This mirrors the clusterer's cohesion checks with leave-one-out examples.
    A positive match must fit both local neighbors and the reference group's
    centroid. Different people provide negative candidates using the same
    effective distance. Existing subclusters define positive appearance modes
    when available, while person IDs remain the negative supervision signal.

    Each person contributes equally to the score, regardless of how many
    assigned photos they have.  Ties prefer the lower (safer) threshold to
    reduce accidental merges between different people.
    """
    values = np.asarray(embeddings, dtype=np.float32)
    labels = np.asarray(person_ids)
    if values.ndim != 2 or values.shape[0] != labels.shape[0]:
        raise ValueError("Embeddings and person labels must have matching rows.")
    if values.shape[0] < 3:
        raise ValueError("At least three assigned faces are required for auto-tuning.")

    unique_people, counts = np.unique(labels, return_counts=True)
    if unique_people.size < 2:
        raise ValueError("Assign faces to at least two people before auto-tuning.")
    if not np.any(counts >= 2):
        raise ValueError("At least one person needs two assigned faces before auto-tuning.")
    if cluster_ids is None:
        appearance_groups = labels.copy()
    else:
        appearance_groups = np.asarray(cluster_ids)
        if appearance_groups.shape != labels.shape:
            raise ValueError("Cluster IDs must align with embedding rows.")

    norms = np.linalg.norm(values, axis=1, keepdims=True)
    if np.any(norms <= 1e-12):
        raise ValueError("Assigned faces contain an invalid zero-length embedding.")
    values = values / norms

    positive_effective = np.full(values.shape[0], np.nan, dtype=np.float32)
    negative_effective = np.full(values.shape[0], np.nan, dtype=np.float32)

    def effective_distance(anchor: np.ndarray, references: np.ndarray) -> float:
        distances = np.sort(1.0 - references @ anchor)
        centroid = np.mean(references, axis=0)
        centroid /= np.linalg.norm(centroid) + 1e-12
        required = [float(distances[0]), float(1.0 - centroid @ anchor)]
        # This mirrors the multi-neighbor requirement once a candidate cluster
        # already contains at least three reference faces.
        if references.shape[0] >= 3:
            required.append(float(distances[1]))
        return float(np.clip(max(required), 0.0, 2.0))

    for row_index in range(values.shape[0]):
        positive_mask = appearance_groups == appearance_groups[row_index]
        positive_mask[row_index] = False
        if not np.any(positive_mask):
            positive_mask = labels == labels[row_index]
            positive_mask[row_index] = False
        if np.any(positive_mask):
            positive_effective[row_index] = effective_distance(
                values[row_index],
                values[positive_mask],
            )

        negative_candidates = []
        for other_person_id in unique_people:
            if other_person_id == labels[row_index]:
                continue
            other_references = values[labels == other_person_id]
            negative_candidates.append(effective_distance(values[row_index], other_references))
        negative_effective[row_index] = min(negative_candidates)

    candidates = np.arange(0.0, 1.0 + step / 2.0, step, dtype=np.float64)
    best: tuple[float, float, float, float] | None = None
    for candidate in candidates:
        same_rates = []
        other_rates = []
        for person_id in unique_people:
            person_mask = labels == person_id
            valid_same = person_mask & np.isfinite(positive_effective)
            if np.any(valid_same):
                same_rates.append(float(np.mean(positive_effective[valid_same] <= candidate)))
            other_rates.append(float(np.mean(negative_effective[person_mask] > candidate)))

        same_accuracy = float(np.mean(same_rates))
        other_accuracy = float(np.mean(other_rates))
        balanced_accuracy = (same_accuracy + other_accuracy) / 2.0
        result = (balanced_accuracy, other_accuracy, same_accuracy, float(candidate))
        if best is None or result[:3] > best[:3]:
            best = result

    assert best is not None
    balanced_accuracy, other_accuracy, same_accuracy, threshold = best
    return {
        "threshold": round(threshold, 2),
        "sample_size": int(values.shape[0]),
        "person_count": int(unique_people.size),
        "same_person_accuracy": round(same_accuracy, 4),
        "different_person_accuracy": round(other_accuracy, 4),
        "balanced_accuracy": round(balanced_accuracy, 4),
        "cohesion_aware": True,
    }


class FaceClustering:
    """Incrementally cluster face embeddings with an HNSW cosine index.

    Args:
        dim: Embedding vector dimension.
        space: HNSW distance metric.

    Embeddings are normalized before insertion. Lower distance thresholds
    produce stricter clusters; higher thresholds reuse clusters more readily.
    """

    def __init__(self, dim: int = 512, space: str = "cosine", *, capacity: int = 200_000):
        """Initialize an empty HNSW clustering index.

        Args:
            dim: Embedding vector dimension.
            space: HNSW distance metric.
        """
        self.dim = dim
        self.space = space
        self._initial_capacity = capacity
        self.index = self._create_index(capacity)
        self._named_index = None
        self._inbox_count = 0
        self._named_count = 0
        self._next_internal_id = 0
        self._internal_to_cluster: dict[int, int] = {}
        self._internal_to_person: dict[int, int | None] = {}
        self._internal_capture: dict[int, object] = {}
        self._person_prototypes: dict[int, np.ndarray] = {}
        self._cluster_sums: dict[int, np.ndarray] = {}
        self._cluster_exact_captures: dict[int, set] = {}
        self._cluster_captures: dict[int, list[object]] = {}
        self._cluster_photos: dict[int, dict[object, list[tuple | None]]] = {}
        self._cluster_witnesses: dict[int, list[np.ndarray]] = {}
        # Near ties between two groups this close join the better one.
        self._tie_merge_threshold: float | None = None
        # Cluster ids start at 1. Zero is avoided because it collides with the
        # "no cluster" sentinel in falsy checks across the stack and cannot be
        # distinguished from an unset id in some UI paths.
        self._next_cluster_id = 1
        self._initialized = False

    def _create_index(self, capacity: int):
        index = hnswlib.Index(space=self.space, dim=self.dim)
        index.init_index(max_elements=capacity, ef_construction=200, M=16)
        index.set_ef(100)
        return index

    @staticmethod
    def _reserve_index(index, additions: int) -> None:
        required = index.get_current_count() + additions
        capacity = index.get_max_elements()
        if required > capacity:
            index.resize_index(max(required, capacity + max(1, capacity // 2)))

    def reserve_cluster_ids_through(self, highest: int) -> None:
        """Keep new inbox IDs above IDs already allocated by storage."""
        self._next_cluster_id = max(self._next_cluster_id, int(highest) + 1)

    @staticmethod
    def _select_prototypes(
        embeddings: np.ndarray,
        max_prototypes: int,
    ) -> np.ndarray:
        """Select deterministic spherical prototypes covering one face group."""
        count = embeddings.shape[0]
        prototype_count = min(
            max_prototypes,
            max(1, int(np.ceil(count / 12.0))),
        )
        if prototype_count == 1:
            center = np.mean(embeddings, axis=0, keepdims=True)
            center /= np.linalg.norm(center, axis=1, keepdims=True) + 1e-12
            return center.astype(np.float32)

        overall_center = np.mean(embeddings, axis=0)
        overall_center /= np.linalg.norm(overall_center) + 1e-12
        first_index = int(np.argmax(embeddings @ overall_center))
        centers = [embeddings[first_index].copy()]
        for _ in range(1, prototype_count):
            similarities = embeddings @ np.vstack(centers).T
            next_index = int(np.argmin(np.max(similarities, axis=1)))
            centers.append(embeddings[next_index].copy())

        centers_array = np.vstack(centers)
        for _ in range(8):
            assignments = np.argmax(embeddings @ centers_array.T, axis=1)
            next_centers = centers_array.copy()
            for center_index in range(prototype_count):
                members = embeddings[assignments == center_index]
                if members.size == 0:
                    continue
                next_centers[center_index] = np.mean(members, axis=0)
            next_centers /= np.linalg.norm(next_centers, axis=1, keepdims=True) + 1e-12
            centers_array = next_centers
        return centers_array.astype(np.float32)

    def _build_person_prototypes(
        self,
        embeddings: np.ndarray,
        cluster_ids: np.ndarray,
        person_ids: np.ndarray,
    ) -> None:
        """Build several appearance prototypes per person while retaining clusters."""
        self._person_prototypes = {}
        valid_people = sorted({int(value) for value in person_ids if int(value) >= 0})
        for person_id in valid_people:
            person_mask = person_ids == person_id
            person_embeddings = embeddings[person_mask]
            person_clusters = cluster_ids[person_mask]
            prototypes = []
            for cluster_id in sorted({int(value) for value in person_clusters}):
                cluster_embeddings = person_embeddings[person_clusters == cluster_id]
                prototypes.append(self._select_prototypes(cluster_embeddings, 3))
            combined = np.vstack(prototypes)
            self._person_prototypes[person_id] = combined

    def _normalize(self, embeddings: np.ndarray) -> np.ndarray:
        """L2-normalize embedding rows.

        Args:
            embeddings: Two-dimensional embedding array.

        Returns:
            Float32 normalized embeddings.
        """
        embeddings = embeddings.astype(np.float32)
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True) + 1e-12
        return embeddings / norms

    def _register_assignment(
        self,
        internal_id: int,
        cluster_id: int,
        person_id: int | None,
        embedding: np.ndarray,
        capture=None,
        photo=None,
        box=None,
    ) -> None:
        """Register index metadata and update the cluster-wide centroid."""
        self._internal_to_cluster[int(internal_id)] = int(cluster_id)
        self._internal_to_person[int(internal_id)] = person_id
        self._internal_capture[int(internal_id)] = capture
        captures = self._cluster_captures.setdefault(cluster_id, [])
        if len(captures) < 3 and not any(same_capture(capture, prior) for prior in captures):
            captures.append(capture)
        photo_keys = _photo_keys(photo, capture, box)
        if photo_keys:
            photo_boxes = self._cluster_photos.setdefault(cluster_id, {})
            for key in photo_keys:
                photo_boxes.setdefault(key, []).append(box)
        keys = exact_capture_keys(capture, photo)
        first_capture = not keys or _first_exact_capture(
            self._cluster_exact_captures.setdefault(cluster_id, set()), keys
        )
        if first_capture:
            if cluster_id in self._cluster_sums:
                self._cluster_sums[cluster_id] += embedding
            else:
                self._cluster_sums[cluster_id] = embedding.astype(np.float32).copy()
        if person_id is None:
            witnesses = self._cluster_witnesses.setdefault(cluster_id, [])
            if not any(float(witness @ embedding) >= 1 - 1e-6 for witness in witnesses):
                if len(witnesses) < 8:
                    witnesses.append(embedding.copy())
                elif float(witnesses[0] @ embedding) < float(witnesses[0] @ witnesses[-1]):
                    witnesses[-1] = embedding.copy()

    def _cluster_centroid(self, cluster_id: int) -> np.ndarray:
        centroid = self._cluster_sums[cluster_id]
        return centroid / (np.linalg.norm(centroid) + 1e-12)

    def load_existing(
        self,
        embeddings: np.ndarray,
        cluster_ids: np.ndarray,
        person_ids: np.ndarray | None = None,
        *,
        capture_ids=None,
        photo_ids=None,
        boxes=None,
    ):
        """Load persisted embeddings into the index.

        Args:
            embeddings: Existing normalized or unnormalized face embeddings.
            cluster_ids: Cluster identifier aligned with each embedding.
            person_ids: Person identifier for each embedding, or ``-1`` for
                unassigned clusters. When omitted, all clusters are unassigned.

        Raises:
            ValueError: If the embedding dimension does not match the index.
        """
        if embeddings.size == 0:
            self._initialized = True
            return

        embeddings = self._normalize(embeddings)
        n, d = embeddings.shape
        if d != self.dim:
            raise ValueError(f"Expected dim {self.dim}, got {d}")
        cluster_ids = np.asarray(cluster_ids, dtype=int)
        if cluster_ids.shape != (n,):
            raise ValueError("Cluster IDs must align with embedding rows")
        if person_ids is None:
            normalized_person_ids = np.full(n, -1, dtype=int)
        else:
            normalized_person_ids = np.asarray(person_ids, dtype=int)
            if normalized_person_ids.shape != (n,):
                raise ValueError("Person IDs must align with embedding rows")

        photos = _metadata(photo_ids, n, "Photo IDs")
        captures = _capture_keys(capture_ids, photos)
        boxes = _metadata(boxes, n, "Boxes")
        valid = np.isfinite(embeddings).all(axis=1) & (np.linalg.norm(embeddings, axis=1) > 1e-12)
        unnamed = valid & (normalized_person_ids < 0)
        named = valid & ~unnamed
        inbox_additions = int(unnamed.sum())
        named_additions = int(named.sum())
        if inbox_additions:
            self._reserve_index(self.index, inbox_additions)
        if named_additions:
            if self._named_index is None:
                self._named_index = self._create_index(max(self._initial_capacity, named_additions))
            else:
                self._reserve_index(self._named_index, named_additions)

        ids = np.arange(self._next_internal_id, self._next_internal_id + n)
        self._next_internal_id += n
        if inbox_additions:
            self.index.add_items(embeddings[unnamed], ids[unnamed], num_threads=1)
            self._inbox_count += inbox_additions
        if named_additions:
            self._named_index.add_items(embeddings[named], ids[named], num_threads=1)
            self._named_count += named_additions

        for row_index, (internal_id, cid, person_id) in enumerate(zip(ids, cluster_ids, normalized_person_ids)):
            cid = int(cid)
            self.reserve_cluster_ids_through(cid)
            if valid[row_index]:
                self._register_assignment(
                    int(internal_id),
                    cid,
                    int(person_id) if int(person_id) >= 0 else None,
                    embeddings[row_index],
                    captures[row_index],
                    photos[row_index],
                    boxes[row_index],
                )

        self._build_person_prototypes(
            embeddings[valid],
            cluster_ids[valid],
            normalized_person_ids[valid],
        )

        self._initialized = True

    def _ensure_initialized(self):
        """Mark an empty index as ready for incremental additions."""
        if not self._initialized:
            self._initialized = True

    def _person_cluster_match(
        self,
        embedding: np.ndarray,
        neighbor_ids: np.ndarray,
        neighbor_distances: np.ndarray,
        distance_threshold: float,
        photo_keys=(),
        box=None,
    ) -> tuple[int, int] | None:
        """Return a confident ``(cluster, person)`` match from labeled neighbors."""
        assigned_neighbors: dict[int, list[tuple[float, int]]] = {}
        close_rows: list[int] = []
        for neighbor_id, distance in zip(neighbor_ids, neighbor_distances):
            internal_id = int(neighbor_id)
            person_id = self._internal_to_person.get(internal_id)
            if person_id is None:
                continue
            if self._photo_conflict(self._internal_to_cluster[internal_id], photo_keys, box):
                continue
            assigned_neighbors.setdefault(person_id, []).append((float(distance), internal_id))
            if distance <= distance_threshold:
                close_rows.append(internal_id)

        close_assigned_people = [
            self._internal_to_person[row] for row in _independent_rows(close_rows, self._internal_capture, 5)
        ]

        if not assigned_neighbors or not close_assigned_people:
            return None

        vote_counts = {person_id: close_assigned_people.count(person_id) for person_id in set(close_assigned_people)}
        scores: list[tuple[float, int]] = []
        for person_id, neighbors in assigned_neighbors.items():
            prototypes = self._person_prototypes.get(person_id)
            if prototypes is None or prototypes.size == 0:
                continue
            prototype_distance = float(np.min(1.0 - prototypes @ embedding))
            distances = {row: distance for distance, row in neighbors}
            nearest_distances = [distances[row] for row in _independent_rows(distances, self._internal_capture, 3)]
            neighbor_distance = float(np.mean(nearest_distances))
            scores.append(((prototype_distance + neighbor_distance) / 2.0, person_id))

        if not scores:
            return None
        scores.sort()
        best_score, best_person_id = scores[0]
        best_votes = vote_counts.get(best_person_id, 0)
        agreement = best_votes / len(close_assigned_people)
        if best_votes < 2 or agreement < 0.6 or best_score > distance_threshold:
            return None

        if len(scores) > 1:
            required_margin = max(0.02, distance_threshold * 0.08)
            if scores[1][0] - best_score < required_margin:
                return None

        _, closest_internal_id = assigned_neighbors[best_person_id][0]
        return self._internal_to_cluster[closest_internal_id], best_person_id

    def _photo_conflict(self, cluster_id, photo_keys, box):
        known = self._cluster_photos.get(cluster_id, {})
        return any(_distinct_boxes(box, other) for key in photo_keys for other in known.get(key, ()))

    def _unassigned_cluster_match(
        self,
        embedding: np.ndarray,
        neighbor_ids: np.ndarray,
        neighbor_distances: np.ndarray,
        distance_threshold: float,
        photo_keys=(),
        box=None,
    ) -> tuple[int | None, bool]:
        """Return a match and whether a burst may have hidden supporting captures."""
        by_cluster: dict[int, list[tuple[int, float]]] = {}
        close_rows: list[int] = []
        for neighbor_id, distance in zip(neighbor_ids, neighbor_distances):
            internal_id = int(neighbor_id)
            if self._internal_to_person.get(internal_id) is not None:
                continue
            cluster_id = self._internal_to_cluster[internal_id]
            by_cluster.setdefault(cluster_id, []).append((internal_id, float(distance)))
            if distance <= distance_threshold:
                close_rows.append(internal_id)

        close_clusters = [
            self._internal_to_cluster[row] for row in _independent_rows(close_rows, self._internal_capture, 5)
        ]

        candidates: list[tuple[float, int]] = []
        burst_blocked = False
        for cluster_id, neighbors in by_cluster.items():
            nearest = neighbors[0][1]
            if nearest > distance_threshold or self._photo_conflict(cluster_id, photo_keys, box):
                continue
            centroid_distance = float(1.0 - self._cluster_centroid(cluster_id) @ embedding)
            if centroid_distance > distance_threshold:
                continue
            witnesses = self._cluster_witnesses[cluster_id]
            margin = min(
                _directional_margin(distance_threshold),
                (distance_threshold - max(nearest, centroid_distance)) * 0.56,
            )
            if len(witnesses) > 1 and any(
                1.0 - float(witness @ embedding) > distance_threshold + margin + 1e-6 for witness in witnesses
            ):
                continue

            support = len(
                _independent_rows(
                    (row for row, distance in neighbors if distance <= distance_threshold), self._internal_capture, 2
                )
            )
            if len(self._cluster_captures[cluster_id]) >= 3:
                if (
                    support == 1
                    and len(neighbors) >= _INBOX_NEIGHBORS // 2
                    and neighbor_distances[-1] <= distance_threshold
                ):
                    burst_blocked = True
                if support < 2 or not close_clusters:
                    continue
                local_votes = close_clusters.count(cluster_id)
                if local_votes < 2 or local_votes / len(close_clusters) < 0.6:
                    continue
            score = (nearest + centroid_distance) / 2.0
            candidates.append((score, cluster_id))

        if not candidates:
            return None, burst_blocked
        candidates.sort()
        if len(candidates) > 1:
            required_margin = max(0.01, distance_threshold * 0.03)
            if candidates[1][0] - candidates[0][0] < required_margin and not self._same_appearance(
                candidates[0][1], candidates[1][1]
            ):
                return None, False
        return candidates[0][1], burst_blocked

    def _same_appearance(self, first: int, second: int) -> bool:
        """Return whether two tied candidates are fragments of one appearance.

        A tie between two distinct people must stay unresolved. A tie between
        two close fragments only decides which fragment grows; starting a third
        group would split the appearance further.
        """
        threshold = self._tie_merge_threshold
        return (
            threshold is not None
            and float(1.0 - self._cluster_centroid(first) @ self._cluster_centroid(second)) <= threshold
        )

    def _query_inbox(self, row, distance_threshold, photo_keys, box):
        count = min(_INBOX_NEIGHBORS, self._inbox_count)
        initial = self._inbox_neighbors(row, count)
        if initial is None:
            return None
        neighbors, distances = initial
        match, burst_blocked = self._unassigned_cluster_match(
            row[0], neighbors[0], distances[0], distance_threshold, photo_keys, box
        )
        if not burst_blocked or self._inbox_count <= count:
            return match

        expanded = self._inbox_neighbors(row, min(_BURST_NEIGHBORS, self._inbox_count))
        if expanded is None:
            return None
        more_neighbors, more_distances = expanded
        # HNSW approximates candidate retrieval. Returned cosine distances are
        # exact for those candidates. Keep candidates from
        # both searches and rerank before applying the same ambiguity checks.
        exact_distances = dict(zip(neighbors[0], distances[0]))
        exact_distances.update(zip(more_neighbors[0], more_distances[0]))
        ranked = sorted(exact_distances.items(), key=lambda item: (item[1], item[0]))
        ids, distances = zip(*ranked)
        match, burst_blocked = self._unassigned_cluster_match(
            row[0], ids, distances, distance_threshold, photo_keys, box
        )
        return None if burst_blocked and len(ids) < self._inbox_count else match

    def _inbox_neighbors(self, row, count):
        try:
            return self.index.knn_query(row, k=count)
        except Exception as error:
            # Tied embeddings can leave too few reachable graph vertices for
            # a fixed-size response. Desktop and JNI report this differently.
            if "Cannot return the results in a contiguous 2D array" not in str(
                error
            ) and "HNSW returned too few neighbors" not in str(error):
                raise
            return None

    def add_and_assign(
        self,
        embeddings: np.ndarray,
        distance_threshold: float = 0.5,
        *,
        allow_person_matches: bool = True,
        capture_ids=None,
        photo_ids=None,
        boxes=None,
        progress_callback: Callable[[int, int], None] | None = None,
        tie_merge_threshold: float | None = None,
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Assign embeddings to nearest clusters and add them to the index.

        Args:
            embeddings: Two-dimensional face embedding array.
            distance_threshold: Maximum cosine distance for cluster reuse.
            tie_merge_threshold: Join the better of two tied unnamed groups
                when their centroids lie within this distance.

        Returns:
            Assigned cluster IDs and generated internal HNSW IDs.

        Raises:
            ValueError: If embeddings are not two-dimensional or use the
                wrong vector dimension.
        """
        self._ensure_initialized()
        self._tie_merge_threshold = tie_merge_threshold

        embeddings = np.asarray(embeddings, dtype=np.float32)
        if embeddings.ndim != 2:
            raise ValueError(f"Expected 2D embeddings, got shape {embeddings.shape}")

        embeddings = self._normalize(embeddings)

        n, d = embeddings.shape
        if d != self.dim:
            raise ValueError(f"Expected dim {self.dim}, got {d}")

        cluster_ids = np.empty(n, dtype=int)
        internal_ids = np.arange(self._next_internal_id, self._next_internal_id + n)
        photos = _metadata(photo_ids, n, "Photo IDs")
        captures = _capture_keys(capture_ids, photos)
        boxes = _metadata(boxes, n, "Boxes")

        for i, internal_id in enumerate(internal_ids):
            if progress_callback is not None and i and i % 32 == 0:
                progress_callback(i, n)
            row = embeddings[i : i + 1]
            embedding = row[0]
            if not np.isfinite(embedding).all() or np.linalg.norm(embedding) <= 1e-12:
                cluster_ids[i] = self._next_cluster_id
                self._next_cluster_id += 1
                self._next_internal_id += 1
                continue
            photo_keys = _photo_keys(photos[i], captures[i], boxes[i])
            person_match = None
            if allow_person_matches and self._named_count:
                neighbors, distances = self._named_index.knn_query(row, k=min(64, self._named_count))
                person_match = self._person_cluster_match(
                    embedding, neighbors[0], distances[0], distance_threshold, photo_keys, boxes[i]
                )
            person_id: int | None = None
            cid = None
            if person_match is not None:
                cid, person_id = person_match
            elif self._inbox_count:
                cid = self._query_inbox(row, distance_threshold, photo_keys, boxes[i])

            index = self.index if person_id is None else self._named_index
            self._reserve_index(index, 1)
            index.add_items(row, [internal_id])
            self._next_internal_id += 1
            if cid is None:
                cid = self._next_cluster_id
                self._next_cluster_id += 1
            if person_id is None:
                self._inbox_count += 1
            else:
                self._named_count += 1
            self._register_assignment(int(internal_id), cid, person_id, embedding, captures[i], photos[i], boxes[i])
            cluster_ids[i] = cid

        if progress_callback is not None:
            progress_callback(n, n)
        return cluster_ids, internal_ids


def cluster_inbox_faces(
    embeddings: np.ndarray,
    distance_threshold: float = 0.5,
    *,
    capture_ids=None,
    photo_ids=None,
    boxes=None,
    stable_ids=None,
    cohesion_threshold: float | None = None,
    outlier_threshold: float | None = None,
    merge_threshold: float | None = None,
    merge_constraints=None,
    progress_callback: Callable[[int, int], None] | None = None,
    stage_callback: Callable[[str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> np.ndarray:
    """Rebuild appearance groups in a stable order and return labels in input order.

    A ``merge_threshold`` resolves near ties between close groups and joins
    close fragments afterwards (see ``services.cluster_merge``), keeping the
    ``merge_constraints`` given by face ID in ``stable_ids``.
    """
    values = np.asarray(embeddings, dtype=np.float32)
    if values.ndim != 2:
        raise ValueError("Expected a two-dimensional embedding matrix")
    count, dimension = values.shape
    photos = _metadata(photo_ids, count, "Photo IDs")
    captures = _capture_keys(capture_ids, photos)
    boxes = _metadata(boxes, count, "Boxes")
    ids = _metadata(stable_ids, count, "Stable IDs")
    if not count:
        return np.empty(0, dtype=int)

    # The same evidence must produce the same partition regardless of import or SQL order.
    canonical = sorted(
        range(count),
        key=lambda row: (
            blake2b(values[row].tobytes(), digest_size=16).digest(),
            repr(photos[row]),
            repr(boxes[row]),
            repr(captures[row]),
            repr(ids[row]),
        ),
    )
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    valid = np.isfinite(norms) & (norms > 1e-12)
    normalized = np.divide(values, norms, out=np.zeros_like(values), where=valid)
    representatives = _exact_crop_representatives((row for row in canonical if valid[row, 0]), photos, captures, boxes)
    seed_rows = [row for row, representative in representatives.items() if row == representative]
    centroid = normalized[seed_rows].mean(axis=0) if seed_rows else np.zeros(dimension, dtype=np.float32)
    scores = normalized @ centroid
    # Peripheral observations seed the index before central bridge faces can join cores.
    order = sorted(canonical, key=lambda row: float(scores[row]))
    indexed = values[order]
    ordered_metadata = {
        "capture_ids": [captures[row] for row in order],
        "photo_ids": [photos[row] for row in order],
        "boxes": [boxes[row] for row in order],
    }
    clusterer = FaceClustering(dim=dimension, capacity=count)
    labels, _ = clusterer.add_and_assign(
        indexed,
        distance_threshold,
        allow_person_matches=False,
        progress_callback=progress_callback,
        tie_merge_threshold=merge_threshold,
        **ordered_metadata,
    )
    del clusterer
    if stage_callback is not None:
        stage_callback("refining")
    labels = consolidate_small_clusters(
        indexed,
        labels,
        distance_threshold,
        check_cancelled=check_cancelled,
        **ordered_metadata,
    )
    labels = split_heterogeneous_clusters(
        indexed,
        labels,
        distance_threshold if cohesion_threshold is None else cohesion_threshold,
        outlier_threshold=outlier_threshold,
        separate_small_outliers=True,
        check_cancelled=check_cancelled,
        **ordered_metadata,
    )
    if merge_threshold is not None:
        from ..services.cluster_merge import constraint_rows, merge_clusters_by_centroid

        cannot_link, rejections = constraint_rows(merge_constraints, None if stable_ids is None else ids, order)
        labels = merge_clusters_by_centroid(
            indexed,
            labels,
            merge_threshold,
            outlier_threshold if outlier_threshold is not None else min(1.0, distance_threshold * 1.12),
            cannot_link=cannot_link,
            rejections=rejections,
            check_cancelled=check_cancelled,
            **ordered_metadata,
        )
    result = np.empty(count, dtype=int)
    result[order] = labels
    return result
