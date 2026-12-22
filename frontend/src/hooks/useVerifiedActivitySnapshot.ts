import { useEffect, useState } from "react";
import { useApiResource, type UseApiResourceOptions } from "./useApiResource";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToConnectionStatus,
  subscribeToVerifiedLibraryIdentity,
} from "../utils/events";

export function useVerifiedActivitySnapshot<T extends { library_id: string }>(
  load: (signal: AbortSignal) => Promise<T>,
  hasPendingWork: (snapshot: T) => boolean,
  options: Pick<UseApiResourceOptions, "topics" | "shouldReload">,
) {
  const [libraryId, setLibraryId] = useState(getVerifiedWorkspaceLibraryId);
  useEffect(() => {
    const unsubscribe = subscribeToVerifiedLibraryIdentity(setLibraryId);
    setLibraryId(getVerifiedWorkspaceLibraryId());
    return unsubscribe;
  }, []);
  const { data, error, loading, reload } = useApiResource(libraryId ?? "", load, {
    ...options,
    active: Boolean(libraryId),
    debounceMs: 350,
  });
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
    const restoreVisible = () => {
      if (!document.hidden) reload();
    };
    document.addEventListener("visibilitychange", restoreVisible);
    return () => {
      unsubscribe();
      document.removeEventListener("visibilitychange", restoreVisible);
    };
  }, [libraryId, reload]);

  useEffect(() => {
    if (!needsFollowup || loading) return;
    const timer = window.setTimeout(() => {
      if (!document.hidden) reload();
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [loading, needsFollowup, reload]);

  return current;
}
