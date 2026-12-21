import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useApiResource } from "../../hooks/useApiResource";
import { API_BASE, requestJson } from "../../utils/api";
import {
  getVerifiedWorkspaceLibraryId, subscribeToConnectionStatus, subscribeToVerifiedLibraryIdentity,
  type ClustersEvent,
} from "../../utils/events";

type WorkState = "idle" | "waiting" | "running";
type SuggestionWork = "groups" | "batch" | "outliers";

interface SuggestionSnapshot {
  library_id: string;
  generation: number;
  state: WorkState;
  face_work?: { batch: WorkState; outliers: WorkState };
  reason?: "import";
}

export const SUGGESTION_ACTIVITY_ID = "library:person-suggestions";

export function suggestionWorkLabel(snapshot: SuggestionSnapshot, work: SuggestionWork) {
  const state = work === "groups" ? snapshot.state : snapshot.face_work?.[work];
  if (!state || state === "idle") return undefined;
  if (state === "waiting" && snapshot.reason === "import") return "Wartet, bis die Importe abgeschlossen sind.";
  if (work === "batch") return state === "running" ? "Gesichter für Sammelvorschläge werden verglichen."
    : "Sammelvorschläge stehen zur Aktualisierung an.";
  if (work === "outliers") return state === "running" ? "Auffällige Gesichter werden eingeordnet."
    : "Die Reihenfolge auffälliger Gesichter steht zur Aktualisierung an.";
  return state === "running" ? "Vorschläge für Gesichtsgruppen werden abgeglichen."
    : "Die Vorschläge stehen zur Aktualisierung an.";
}

function hasPendingWork(snapshot: SuggestionSnapshot) {
  return snapshot.state !== "idle" || (snapshot.face_work &&
    (snapshot.face_work.batch !== "idle" || snapshot.face_work.outliers !== "idle"));
}

const topics = ["person-suggestions", "clusters"] as const;
const fallback = "Der Stand der Vorschläge ist gerade nicht verfügbar.";
const SuggestionActivityContext = createContext<SuggestionSnapshot | undefined>(undefined);

export function SuggestionActivityProvider({ children }: { children: ReactNode }) {
  const [libraryId, setLibraryId] = useState(getVerifiedWorkspaceLibraryId);
  useEffect(() => {
    const unsubscribe = subscribeToVerifiedLibraryIdentity(setLibraryId);
    setLibraryId(getVerifiedWorkspaceLibraryId());
    return unsubscribe;
  }, []);
  const { data, error, loading, reload } = useApiResource(
    libraryId ?? "",
    (signal) => requestJson<SuggestionSnapshot>(`${API_BASE}/person-suggestions/status`, { signal }, fallback),
    {
      active: Boolean(libraryId),
      topics,
      debounceMs: 350,
      shouldReload: (topic, event: ClustersEvent | undefined) =>
        topic === "person-suggestions" || !["background_progress", "library_identity"].includes(event?.reason ?? ""),
    },
  );
  const current = data?.library_id === libraryId && !error ? data : undefined;
  const needsFollowup = Boolean(error || (current && hasPendingWork(current)));
  useEffect(() => {
    if (!libraryId) return;
    let disconnected = false;
    const unsubscribe = subscribeToConnectionStatus((status) => {
      if (status !== "open") disconnected = true;
      else if (disconnected) {
        disconnected = false;
        reload();
      }
    });
    const restoreVisible = () => { if (!document.hidden) reload(); };
    document.addEventListener("visibilitychange", restoreVisible);
    return () => {
      unsubscribe();
      document.removeEventListener("visibilitychange", restoreVisible);
    };
  }, [libraryId, reload]);

  useEffect(() => {
    if (!needsFollowup || loading) return;
    const timeout = window.setTimeout(() => {
      if (!document.hidden) reload();
    }, 5000);
    return () => window.clearTimeout(timeout);
  }, [loading, needsFollowup, reload]);

  const activity = useMemo(() => current && hasPendingWork(current) ? current : undefined,
    [current?.state, current?.face_work?.batch, current?.face_work?.outliers, current?.reason,
      current?.library_id, current?.generation]);
  return <SuggestionActivityContext.Provider value={activity}>{children}</SuggestionActivityContext.Provider>;
}

export function useSuggestionActivity() {
  return useContext(SuggestionActivityContext);
}
