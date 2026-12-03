import { useEffect, useRef, useState } from "react";
import { fetchSemanticSearchStatus, type SemanticSearchStatus } from "./semanticSearchApi";

export function useSemanticSearchStatus() {
  const [status, setStatus] = useState<SemanticSearchStatus>();
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const inFlight = useRef(false);

  useEffect(() => {
    if (busy) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function read() {
      try {
        const next = await fetchSemanticSearchStatus(controller.signal);
        if (controller.signal.aborted) return;
        setStatus(next);
        setError("");
        if (next.enabled && !next.paused && next.state !== "unavailable") {
          timer = window.setTimeout(() => void read(), 4000);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Status konnte nicht geladen werden.");
      }
    }
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [busy, refresh]);

  const change = async (action: () => Promise<SemanticSearchStatus>) => {
    if (inFlight.current) return false;
    inFlight.current = true;
    setActionError("");
    setBusy(true);
    try {
      setStatus(await action());
      return true;
    } catch (failure) {
      setActionError(failure instanceof Error ? failure.message : "Die Änderung konnte nicht gespeichert werden.");
      return false;
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return { status, error, actionError, busy, change, retry: () => setRefresh((value) => value + 1) };
}
