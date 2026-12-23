/**
 * Paging through the person suggestion list (`GET /api/person-suggestions`
 * with `fields=summary`, `limit` and `cursor`). Kept free of browser globals so
 * the rules can be unit-tested in Node.
 */
import type { PersonSuggestionPage, PersonSuggestionSummary } from "./api";

export interface PersonSuggestionList {
  items: PersonSuggestionSummary[];
  /** Every listed suggestion according to the server, loaded or not. */
  total: number;
  generation: string | null;
  libraryId: string | null;
  /** Cursor of the next page; null once everything is loaded. */
  nextCursor: string | null;
  pending: boolean;
  reviewable?: boolean;
}

export type FetchSuggestionPage = (
  query: { limit: number; cursor?: string | null },
  signal: AbortSignal,
) => Promise<PersonSuggestionPage>;

/** Suggestions shown per „Weitere laden“ step. */
export const SUGGESTION_PAGE_SIZE = 50;
/** Largest page the server serves; used when many suggestions are needed at once. */
export const SUGGESTION_BULK_PAGE_SIZE = 200;
/** A list that keeps changing while it is paged is read again at most this often. */
const MAX_RESTARTS = 3;

export const EMPTY_SUGGESTION_LIST: PersonSuggestionList = {
  items: [],
  total: 0,
  generation: null,
  libraryId: null,
  nextCursor: null,
  pending: false,
};

/**
 * Appends a page. A renamed person can list a suggestion a second time on a
 * later page: it keeps its first place and takes the newer data.
 */
export function appendSuggestionPage(
  items: readonly PersonSuggestionSummary[],
  page: readonly PersonSuggestionSummary[],
) {
  const index = new Map(items.map((item, position) => [item.cluster_id, position]));
  const merged = items.slice();
  for (const item of page) {
    const position = index.get(item.cluster_id);
    if (position === undefined) {
      index.set(item.cluster_id, merged.length);
      merged.push(item);
    } else {
      merged[position] = item;
    }
  }
  return merged;
}

function fromPage(
  page: PersonSuggestionPage,
  items: PersonSuggestionSummary[],
): PersonSuggestionList {
  return {
    items,
    total: Math.max(page.total, items.length),
    generation: page.generation,
    libraryId: page.libraryId,
    nextCursor: page.nextCursor,
    pending: page.pending,
    reviewable: page.reviewable,
  };
}

const samePublication = (list: PersonSuggestionList, page: PersonSuggestionPage) =>
  list.generation === page.generation && list.libraryId === page.libraryId;

function pageSize(wanted: number, loaded: number) {
  const missing = wanted - loaded;
  if (missing <= SUGGESTION_PAGE_SIZE) return SUGGESTION_PAGE_SIZE;
  return Math.min(SUGGESTION_BULK_PAGE_SIZE, missing);
}

/**
 * Loads the list from the start until at least `wanted` suggestions are there
 * (`Infinity`: all of them). When the published generation or the library
 * changes between pages, it starts over so no page mixes two publications.
 */
export async function loadSuggestionList(
  fetchPage: FetchSuggestionPage,
  wanted: number,
  signal: AbortSignal,
) {
  return continueSuggestionList(fetchPage, undefined, wanted, signal);
}

/**
 * Continues `list` until `wanted` suggestions are loaded. Without a list, or
 * when the list changed since, it reads from the start.
 */
export async function continueSuggestionList(
  fetchPage: FetchSuggestionPage,
  list: PersonSuggestionList | undefined,
  wanted: number,
  signal: AbortSignal,
): Promise<PersonSuggestionList> {
  let restarts = 0;
  let current = list;
  for (;;) {
    if (current && (current.nextCursor === null || current.items.length >= wanted)) return current;
    const page = await fetchPage(
      {
        limit: pageSize(wanted, current?.items.length ?? 0),
        cursor: current?.nextCursor,
      },
      signal,
    );
    if (current && !samePublication(current, page)) {
      // The list changed between two pages: start over unless that keeps happening.
      if (restarts >= MAX_RESTARTS) return { ...current, nextCursor: null };
      restarts += 1;
      current = undefined;
      continue;
    }
    current = fromPage(page, appendSuggestionPage(current?.items ?? [], page.items));
  }
}

/** Removes suggestions that were decided here, keeping the count of the rest. */
export function withoutSuggestions(
  list: PersonSuggestionList,
  keep: (item: PersonSuggestionSummary) => boolean,
) {
  const items = list.items.filter(keep);
  if (items.length === list.items.length) return list;
  return {
    ...list,
    items,
    total: Math.max(items.length, list.total - (list.items.length - items.length)),
  };
}
