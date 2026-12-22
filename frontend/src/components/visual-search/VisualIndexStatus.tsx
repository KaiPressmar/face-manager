import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToVerifiedLibraryIdentity,
} from "../../utils/events";
import { fetchVisualSearchStatus, type VisualSearchStatus } from "./visualSearchApi";

function useVisualIndex() {
  const identity = useRef(getVerifiedWorkspaceLibraryId());
  const request = useRef<AbortController>();
  const mutation = useRef(false);
  const [status, setStatus] = useState<VisualSearchStatus>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [observers, setObservers] = useState(0);
  const observed = observers > 0;
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const observe = useCallback(() => {
    setObservers((count) => count + 1);
    return () => setObservers((count) => count - 1);
  }, []);

  useEffect(
    () =>
      subscribeToVerifiedLibraryIdentity((verified) => {
        if (verified === identity.current) return;
        identity.current = verified;
        request.current?.abort();
        setStatus(undefined);
        setError("");
        refresh();
      }),
    [refresh],
  );

  useEffect(() => {
    if (!observed) {
      setStatus(undefined);
      setError("");
      return;
    }
    if (busy) return;
    const controller = new AbortController();
    request.current = controller;
    let timer: number | undefined;
    async function read() {
      if (document.hidden) return;
      try {
        const next = await fetchVisualSearchStatus(controller.signal);
        if (controller.signal.aborted) return;
        setStatus(next);
        setError("");
        if (next.enabled && !next.paused && next.state !== "unavailable") {
          const busyIndex = next.state === "pending" || next.state === "indexing";
          timer = window.setTimeout(() => void read(), busyIndex ? 1800 : 5000);
        }
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(
          failure instanceof Error
            ? failure.message
            : "Der Stand der Bildähnlichkeit konnte nicht geladen werden.",
        );
        timer = window.setTimeout(() => void read(), 5000);
      }
    }
    const resume = () => {
      if (!document.hidden) refresh();
    };
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("online", refresh);
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("online", refresh);
    };
  }, [busy, observed, revision, refresh]);

  const change = async (action: () => Promise<VisualSearchStatus>) => {
    if (mutation.current) return false;
    const startedIn = identity.current;
    mutation.current = true;
    request.current?.abort();
    setBusy(true);
    try {
      const next = await action();
      if (identity.current !== startedIn) return false;
      setStatus(next);
      setError("");
      return true;
    } finally {
      mutation.current = false;
      setBusy(false);
      refresh();
    }
  };

  return { status, error, busy, change, refresh, observe };
}

const VisualIndexContext = createContext<ReturnType<typeof useVisualIndex> | undefined>(undefined);

export function VisualIndexStatusProvider({ children }: { children: ReactNode }) {
  const value = useVisualIndex();
  return <VisualIndexContext.Provider value={value}>{children}</VisualIndexContext.Provider>;
}

export function useVisualIndexStatus(active = true) {
  const value = useContext(VisualIndexContext);
  const observe = value?.observe;
  useEffect(() => (active ? observe?.() : undefined), [active, observe]);
  if (!value) throw new Error("VisualIndexStatusProvider is required");
  return value;
}
