import { API_BASE, requestJson, type FaceActionHistory } from "./api";
import { HISTORY_MAX_ENTRIES, HISTORY_PAGE_SIZE } from "./faceHistoryLabel";

/** Like `fetchFaceActionHistory`, but asks for more than the default ten entries when needed. */
export function fetchFaceActionHistoryEntries(
  limit: number,
  signal?: AbortSignal,
): Promise<FaceActionHistory> {
  const bounded = Math.min(HISTORY_MAX_ENTRIES, Math.max(1, limit));
  // The default page uses the plain URL, so it stays identical to the regular history request.
  const query =
    bounded === HISTORY_PAGE_SIZE ? "" : `?${new URLSearchParams({ limit: String(bounded) })}`;
  return requestJson(
    `${API_BASE}/faces/action-history${query}`,
    { signal },
    "Änderungen konnten nicht geladen werden.",
  );
}
