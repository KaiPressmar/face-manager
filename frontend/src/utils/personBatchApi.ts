import { API_BASE, requestJson } from "./api";

/** One face declined for a person with „Nicht diese Person“. */
export interface PersonBatchDismissal {
  face_id: number;
  dismissed_at: string | null;
}

export interface PersonBatchDismissals {
  person_id: number;
  person_name: string;
  total: number;
  offset: number;
  limit: number;
  items: PersonBatchDismissal[];
}

/** The faces declined for the person, newest first. */
export async function fetchPersonBatchDismissals(
  personId: number,
  options: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<PersonBatchDismissals> {
  const params = new URLSearchParams({
    person_id: String(personId),
    limit: String(options.limit ?? 100),
    offset: String(options.offset ?? 0),
  });
  return requestJson<PersonBatchDismissals>(
    `${API_BASE}/person-batch-suggestions/dismissals?${params}`,
    { signal },
    "Die abgelehnten Vorschläge konnten nicht geladen werden.",
  );
}

/** Propose the faces to the person again. Other decisions stay untouched. Returns the number restored. */
export async function restorePersonBatchDismissals(
  personId: number,
  faceIds: number[],
): Promise<number> {
  const payload = await requestJson<{ restored_count?: number }>(
    `${API_BASE}/person-batch-suggestions/dismiss`,
    {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ person_id: personId, face_ids: faceIds }),
    },
    "Die Gesichter konnten nicht wieder vorgeschlagen werden.",
  );
  return Number(payload?.restored_count) || 0;
}
