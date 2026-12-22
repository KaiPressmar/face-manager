import { getVerifiedWorkspaceLibraryId } from "./events";
import { MAX_RECENT_PERSONS, pushRecentPersonId } from "./personNameCore";

/** Recently used people for the name list: ids only, per library, never names or photos. */
function storageKey(): string {
  const libraryId = getVerifiedWorkspaceLibraryId();
  return libraryId ? `face-manager:recent-persons:${libraryId}` : "face-manager:recent-persons";
}

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : (window.localStorage ?? null);
  } catch {
    return null;
  }
}

export function recentPersonIds(): number[] {
  try {
    const parsed: unknown = JSON.parse(storage()?.getItem(storageKey()) ?? "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((id): id is number => Number.isInteger(id)).slice(0, MAX_RECENT_PERSONS);
  } catch {
    return [];
  }
}

export function rememberPerson(personId: number): void {
  if (!Number.isInteger(personId)) return;
  try {
    storage()?.setItem(
      storageKey(),
      JSON.stringify(pushRecentPersonId(recentPersonIds(), personId)),
    );
  } catch {
    // Storage may be full or blocked; the list then simply stays unsorted.
  }
}
