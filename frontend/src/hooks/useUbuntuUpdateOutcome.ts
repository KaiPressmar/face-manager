import { useEffect, useState } from "react";
import { fetchUpdateDownloadState, type UbuntuInstallResult } from "../utils/api";

const POLL_DELAY_MS = 1500;
const REQUEST_TIMEOUT_MS = 5000;
const WATCH_LIMIT_MS = 120_000;

export function useUbuntuUpdateOutcome(active: boolean, version?: string) {
  const [snapshot, setSnapshot] = useState<{
    version?: string;
    outcome: UbuntuInstallResult | null;
  }>({ outcome: null });

  useEffect(() => {
    if (!active) return;
    let stopped = false;
    let pending = false;
    let pollTimer: number | undefined;
    let requestTimer: number | undefined;
    let request: AbortController | undefined;

    function stop() {
      stopped = true;
      window.clearTimeout(watchTimer);
      window.clearTimeout(pollTimer);
      window.clearTimeout(requestTimer);
      request?.abort();
    }

    async function refresh() {
      const current = new AbortController();
      request = current;
      requestTimer = window.setTimeout(() => current.abort(), REQUEST_TIMEOUT_MS);
      try {
        const { ubuntu_installation } = await fetchUpdateDownloadState(current.signal);
        if (stopped) return;
        const outcome =
          !version || ubuntu_installation?.version === version
            ? (ubuntu_installation ?? null)
            : null;
        pending = outcome?.status === "pending";
        setSnapshot((previous) =>
          previous.version === version &&
          previous.outcome?.version === outcome?.version &&
          previous.outcome?.status === outcome?.status &&
          previous.outcome?.exit_code === outcome?.exit_code
            ? previous
            : { version, outcome },
        );
      } catch {
        // A transient failure may be retried while a pending outcome is known.
      } finally {
        window.clearTimeout(requestTimer);
        request = undefined;
      }
      if (stopped) return;
      if (pending) pollTimer = window.setTimeout(refresh, POLL_DELAY_MS);
      else stop();
    }

    const watchTimer = window.setTimeout(stop, WATCH_LIMIT_MS);
    void refresh();
    return stop;
  }, [active, version]);

  return active && snapshot.version === version ? snapshot.outcome : null;
}
