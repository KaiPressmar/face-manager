import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useApiResource } from "../../hooks/useApiResource";
import { API_BASE, requestJson } from "../../utils/api";
import {
  getVerifiedWorkspaceLibraryId, subscribeToConnectionStatus, subscribeToVerifiedLibraryIdentity,
  type ClustersEvent,
} from "../../utils/events";

interface SuggestionSnapshot {
  library_id: string;
  generation: number;
  state: "idle" | "waiting" | "running";
  reason?: "import";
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
  const needsFollowup = Boolean(error || (current && current.state !== "idle"));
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

  const activity = useMemo(() => current?.state === "idle" ? undefined : current,
    [current?.state, current?.reason, current?.library_id, current?.generation]);
  return <SuggestionActivityContext.Provider value={activity}>{children}</SuggestionActivityContext.Provider>;
}

export function useSuggestionActivity() {
  return useContext(SuggestionActivityContext);
}
