import { API_BASE, requestJson, type FaceActionHistory } from "./api";
import { HISTORY_MAX_ENTRIES } from "./faceHistoryLabel";

/** Like `fetchFaceActionHistory`, but asks for more than the default ten entries. */
export function fetchFaceActionHistoryEntries(limit: number, signal?: AbortSignal): Promise<FaceActionHistory> {
  const query = new URLSearchParams({ limit: String(Math.min(HISTORY_MAX_ENTRIES, Math.max(1, limit))) });
  return requestJson(`${API_BASE}/faces/action-history?${query}`, { signal }, "Änderungen konnten nicht geladen werden.");
}
