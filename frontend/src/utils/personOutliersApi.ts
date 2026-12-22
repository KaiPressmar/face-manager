import {
  API_BASE,
  applyAssignmentReviewFaces,
  batchUpdateFaces,
  requestJson,
  type AssignmentReviewFace,
  type FaceHistoryAction,
} from "./api";
import {
  assignmentOrigin,
  OUTLIER_PAGE_SIZE,
  type OutlierGroupPage,
  type PersonOutlier,
  type PersonOutlierPage,
} from "./personOutliers";

const MAX_PAGE = 200;

export async function fetchPersonOutliers(
  personId: number,
  {
    offset = 0,
    limit = OUTLIER_PAGE_SIZE,
    signal,
  }: { offset?: number; limit?: number; signal?: AbortSignal } = {},
): Promise<PersonOutlierPage> {
  const query = new URLSearchParams({
    limit: String(Math.min(MAX_PAGE, Math.max(1, limit))),
    offset: String(offset),
  });
  return requestJson(
    `${API_BASE}/persons/${personId}/outliers?${query}`,
    { signal },
    "Die unsicheren Gesichter konnten nicht geladen werden.",
  );
}

export function fetchPersonOutlierGroups(
  personId: number,
  signal?: AbortSignal,
): Promise<OutlierGroupPage> {
  return requestJson(
    `${API_BASE}/persons/${personId}/outlier-groups`,
    { signal },
    "Die unsicheren Gruppen konnten nicht geladen werden.",
  );
}

/** Loads the first `count` faces again, in as many requests as the server page limit needs. */
export async function fetchPersonOutliersUpTo(
  personId: number,
  count: number,
  signal?: AbortSignal,
): Promise<PersonOutlierPage> {
  let page = await fetchPersonOutliers(personId, { limit: Math.min(MAX_PAGE, count), signal });
  while (page.items.length < count && page.items.length < page.total) {
    const next = await fetchPersonOutliers(personId, {
      offset: page.items.length,
      limit: Math.min(MAX_PAGE, count - page.items.length),
      signal,
    });
    if (next.library_id !== page.library_id || next.items.length === 0) break;
    page = {
      ...page,
      items: [...page.items, ...next.items],
      pending: page.pending || next.pending,
      total: next.total,
    };
  }
  return page;
}

/** The shape the existing correction endpoints expect, so they can compare against the stored assignment. */
export function outlierAsReviewFace(
  item: PersonOutlier,
  person: { id: number; name: string },
): AssignmentReviewFace {
  return {
    face_id: item.face_id,
    image_id: item.image_id,
    cluster_id: item.cluster_id,
    person_id: person.id,
    person_name: person.name,
    review_status: "active",
    assignment_origin: assignmentOrigin(item),
    is_trusted: item.is_confirmed,
  };
}

export interface OutlierMoveTarget {
  /** Missing for a person that does not exist yet. */
  id?: number;
  name: string;
}

type Saved = { history_action?: FaceHistoryAction | null };

/** Moves faces to another person; the old person is rejected for them so they do not come back. */
export async function moveOutliersToPerson(
  items: PersonOutlier[],
  person: { id: number; name: string },
  target: OutlierMoveTarget,
  libraryId: string,
): Promise<Saved> {
  return applyAssignmentReviewFaces(
    "assign_person",
    items.map((item) => outlierAsReviewFace(item, person)),
    libraryId,
    target,
  );
}

/** Moves faces to "Ohne Namen". */
export async function removeOutliersFromPerson(
  items: PersonOutlier[],
  person: { id: number; name: string },
  libraryId: string,
): Promise<Saved> {
  return applyAssignmentReviewFaces(
    "move_to_unnamed",
    items.map((item) => outlierAsReviewFace(item, person)),
    libraryId,
  );
}

/** Marks detections as "Kein Gesicht". */
export async function markOutliersNotFace(
  items: PersonOutlier[],
  person: { id: number; name: string },
  libraryId: string,
): Promise<Saved> {
  return batchUpdateFaces({
    action: "mark_not_face",
    face_ids: items.map((item) => item.face_id),
    expected_library_id: libraryId,
    expected_faces: items.map((item) => ({
      id: item.face_id,
      cluster_id: item.cluster_id,
      review_status: "active" as const,
      person_name: person.name,
    })),
  });
}
