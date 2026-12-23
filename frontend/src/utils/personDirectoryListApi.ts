import { API_BASE, requestJson } from "./api";
import type { PersonDirectoryPage } from "./personDirectoryApi";

/** Open review work reported with the directory; cheap counts, not the review lists. */
export interface PersonReviewCounts {
  /** Groups of unnamed faces still to check. */
  open_groups: number;
  /** Of the work above, groups that already have a suggested person. */
  suggestions: number;
}

export interface PersonDirectoryListing extends PersonDirectoryPage {
  review_counts?: PersonReviewCounts;
}

/** One page of the directory with an optional sort order (`faces`: most faces first; default: by name). */
export async function fetchPersonDirectoryListing({
  search = "",
  offset = 0,
  limit = 24,
  signal,
  needsReview = false,
  sort,
}: {
  search?: string;
  offset?: number;
  limit?: number;
  signal?: AbortSignal;
  needsReview?: boolean;
  sort?: string;
} = {}): Promise<PersonDirectoryListing> {
  const query = new URLSearchParams({ search, offset: String(offset), limit: String(limit) });
  if (needsReview) query.set("needs_review", "true");
  if (sort) query.set("sort", sort);
  return requestJson(
    `${API_BASE}/person-directory?${query}`,
    { signal },
    "Das Personenverzeichnis konnte nicht geladen werden.",
  );
}
