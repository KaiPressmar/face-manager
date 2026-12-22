import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchSharedLibrary, sharedLibraryFolders, type SharedLibraryState } from "../utils/api";
import { subscribeToTopic } from "../utils/events";

export function useSharedLibrary() {
  const [resource, setResource] = useState<SharedLibraryState | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const resourceJson = useRef<string>();
  const readInFlight = useRef<AbortController | null>(null);
  const mutationInFlight = useRef(false);
  const libraryGeneration = useRef(0);

  const publish = useCallback((next: SharedLibraryState) => {
    // Keep workspace props stable when polling returns the same snapshot.
    const json = JSON.stringify(next);
    if (resourceJson.current !== json) {
      resourceJson.current = json;
      setResource(next);
    }
    setReadError(null);
  }, []);

  const refresh = useCallback(
    async (force = false) => {
      if (mutationInFlight.current || (readInFlight.current && !force)) return null;
      readInFlight.current?.abort();
      const controller = new AbortController();
      readInFlight.current = controller;
      try {
        const next = await fetchSharedLibrary(controller.signal);
        if (controller.signal.aborted) return null;
        publish(next);
        return next;
      } catch (error) {
        if (!controller.signal.aborted) {
          setReadError(
            error instanceof Error
              ? error.message
              : "Der gemeinsame Stand konnte nicht geladen werden.",
          );
        }
        return null;
      } finally {
        if (readInFlight.current === controller) readInFlight.current = null;
      }
    },
    [publish],
  );

  const mutate = useCallback(
    async (action: () => Promise<SharedLibraryState>) => {
      if (mutationInFlight.current) return null;
      const startedIn = libraryGeneration.current;
      mutationInFlight.current = true;
      readInFlight.current?.abort();
      readInFlight.current = null;
      setWorking(true);
      try {
        const next = await action();
        if (startedIn !== libraryGeneration.current) return null;
        publish(next);
        return next;
      } catch (error) {
        if (startedIn !== libraryGeneration.current) return null;
        throw error;
      } finally {
        mutationInFlight.current = false;
        setWorking(false);
        if (startedIn !== libraryGeneration.current) void refresh();
      }
    },
    [publish, refresh],
  );

  useEffect(() => {
    void refresh();
    const unsubscribe = subscribeToTopic<{ reason?: string }>("clusters", (event) => {
      if (event?.reason !== "database_import") return;
      // Replaced libraries must never show cases from a previous snapshot.
      // The event follows authoritative identity verification on current servers.
      libraryGeneration.current += 1;
      resourceJson.current = undefined;
      readInFlight.current?.abort();
      readInFlight.current = null;
      setResource(null);
      setReadError(null);
      void refresh();
    });
    return () => {
      unsubscribe();
      readInFlight.current?.abort();
      readInFlight.current = null;
    };
  }, [refresh]);

  const folders = useMemo(() => sharedLibraryFolders(resource), [resource]);
  const configured = folders.length > 0;
  useEffect(() => {
    if (!configured) return;
    const refreshVisible = () => {
      if (!document.hidden) void refresh();
    };
    const timer = window.setInterval(refreshVisible, 5000);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [configured, refresh]);

  return useMemo(
    () => ({ resource, readError, working, configured, folders, refresh, mutate }),
    [resource, readError, working, configured, folders, refresh, mutate],
  );
}

export type SharedLibraryController = ReturnType<typeof useSharedLibrary>;
