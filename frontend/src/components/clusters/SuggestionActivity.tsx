import { createContext, useContext, useMemo, type ReactNode } from "react";
import { useVerifiedActivitySnapshot } from "../../hooks/useVerifiedActivitySnapshot";
import { API_BASE, requestJson } from "../../utils/api";
import type { ClustersEvent } from "../../utils/events";

type WorkState = "idle" | "waiting" | "running";
type SuggestionWork = "groups" | "batch" | "outliers";

interface SuggestionSnapshot {
  library_id: string;
  generation: number;
  state: WorkState;
  face_work?: { batch: WorkState; outliers: WorkState };
  reason?: "import";
  blocking_import_job_id?: string;
}

export const SUGGESTION_ACTIVITY_ID = "library:person-suggestions";

function suggestionWorkState(snapshot: SuggestionSnapshot, work: SuggestionWork) {
  return work === "groups" ? snapshot.state : snapshot.face_work?.[work];
}

export function suggestionBlockerActivityId(
  snapshot: SuggestionSnapshot | undefined,
  work: SuggestionWork,
) {
  if (
    snapshot?.reason === "import" &&
    snapshot.blocking_import_job_id &&
    suggestionWorkState(snapshot, work) === "waiting"
  ) {
    return `import:${snapshot.blocking_import_job_id}`;
  }
}

export function suggestionWorkLabel(snapshot: SuggestionSnapshot, work: SuggestionWork) {
  const state = suggestionWorkState(snapshot, work);
  if (!state || state === "idle") return undefined;
  if (state === "waiting" && snapshot.reason === "import")
    return "Wartet, bis die Importe abgeschlossen sind.";
  if (work === "batch")
    return state === "running"
      ? "Gesichter für Sammelvorschläge werden verglichen."
      : "Sammelvorschläge stehen zur Aktualisierung an.";
  if (work === "outliers")
    return state === "running"
      ? "Auffällige Gesichter werden eingeordnet."
      : "Die Reihenfolge auffälliger Gesichter steht zur Aktualisierung an.";
  return state === "running"
    ? "Vorschläge für Gesichtsgruppen werden abgeglichen."
    : "Die Vorschläge stehen zur Aktualisierung an.";
}

function hasPendingWork(snapshot: SuggestionSnapshot) {
  const faceWork = snapshot.face_work;
  return (
    snapshot.state !== "idle" ||
    Boolean(faceWork && (faceWork.batch !== "idle" || faceWork.outliers !== "idle"))
  );
}

const topics = ["person-suggestions", "clusters"] as const;
const fallback = "Der Stand der Vorschläge ist gerade nicht verfügbar.";
const SuggestionActivityContext = createContext<SuggestionSnapshot | undefined>(undefined);

export function SuggestionActivityProvider({ children }: { children: ReactNode }) {
  const current = useVerifiedActivitySnapshot(
    (signal) =>
      requestJson<SuggestionSnapshot>(
        `${API_BASE}/person-suggestions/status`,
        { signal },
        fallback,
      ),
    hasPendingWork,
    {
      topics,
      shouldReload: (topic, event: ClustersEvent | undefined) =>
        topic === "person-suggestions" ||
        !["background_progress", "library_identity"].includes(event?.reason ?? ""),
    },
  );
  const activity = useMemo(
    () => (current && hasPendingWork(current) ? current : undefined),
    [
      current?.state,
      current?.face_work?.batch,
      current?.face_work?.outliers,
      current?.reason,
      current?.blocking_import_job_id,
      current?.library_id,
      current?.generation,
    ],
  );
  return (
    <SuggestionActivityContext.Provider value={activity}>
      {children}
    </SuggestionActivityContext.Provider>
  );
}

export function useSuggestionActivity() {
  return useContext(SuggestionActivityContext);
}
