import { useEffect, useRef, useState } from "react";
import { fetchSemanticSearchStatus, type SemanticSearchStatus } from "./semanticSearchApi";

const STATUS_POLL_MS = 4000;
const MAX_STATUS_RETRY_MS = 30000;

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
    let retryDelay = STATUS_POLL_MS;
    async function read() {
      try {
        const next = await fetchSemanticSearchStatus(controller.signal);
        if (controller.signal.aborted) return;
        setStatus(next);
        setError("");
        retryDelay = STATUS_POLL_MS;
        if (next.enabled && !next.paused && next.state !== "unavailable") {
          timer = window.setTimeout(() => void read(), STATUS_POLL_MS);
        }
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(failure instanceof Error ? failure.message : "Status konnte nicht geladen werden.");
        timer = window.setTimeout(() => void read(), retryDelay);
        retryDelay = Math.min(retryDelay * 2, MAX_STATUS_RETRY_MS);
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
