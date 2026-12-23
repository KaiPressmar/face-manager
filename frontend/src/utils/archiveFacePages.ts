/**
 * Paging through the faces of an archive queue („Aussortiert“). The server
 * slices the queue in a fixed photo order; pages are appended and a face that
 * shifted onto the next page after a change is listed once.
 */
import type { FaceReviewGroupDetails } from "./api";

export type FetchArchivePage = (page: {
  offset: number;
  limit: number;
}) => Promise<FaceReviewGroupDetails | null>;

/** Faces still missing after the loaded pages; 0 when the queue came in one piece. */
export function missingArchiveFaces(details: FaceReviewGroupDetails | null | undefined) {
  if (!details || details.total === undefined) return 0;
  return Math.max(0, details.total - details.faces.length);
}

/**
 * Loads pages after `from` (or from the start) until `wanted` faces or the
 * whole queue are there. A server without paging answers with the whole queue.
 */
export async function loadArchiveFaces(
  fetchPage: FetchArchivePage,
  from: FaceReviewGroupDetails | null,
  wanted: number,
  pageSize: number,
): Promise<FaceReviewGroupDetails | null> {
  let details = from;
  while (!details || (missingArchiveFaces(details) > 0 && details.faces.length < wanted)) {
    const page = await fetchPage({ offset: details?.faces.length ?? 0, limit: pageSize });
    if (!page) return details;
    if (page.total === undefined) return page;
    if (page.faces.length === 0)
      return { ...page, faces: details?.faces ?? [], total: details?.faces.length ?? 0 };
    if (!details) {
      details = page;
      continue;
    }
    const known = new Set(details.faces.map((face) => face.id));
    const added = page.faces.filter((face) => !known.has(face.id));
    // Only faces seen already: the queue changed meanwhile; the reload after that change reads it anew.
    if (!added.length) return details;
    details = { ...page, faces: [...details.faces, ...added] };
  }
  return details;
}
