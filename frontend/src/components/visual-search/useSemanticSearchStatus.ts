import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  createElement,
  type ReactNode,
} from "react";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToVerifiedLibraryIdentity,
} from "../../utils/events";
import {
  fetchSemanticSearchStatus,
  type SemanticModelOperation,
  type SemanticSearchStatus,
} from "./semanticSearchApi";

const STATUS_POLL_MS = 4000;
const MAX_STATUS_RETRY_MS = 30000;

type ModelMethod = "download" | "file";
export type ModelActivity = { method: ModelMethod } & (
  | { state: "running"; operation?: SemanticModelOperation }
  | { state: "completed" }
  | { state: "failed"; error: string }
);

function useSemanticSearchController() {
  const [status, setStatus] = useState<SemanticSearchStatus>();
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [modelActivity, setModelActivity] = useState<ModelActivity>();
  const [refresh, setRefresh] = useState(0);
  const [listeners, setListeners] = useState(0);
  const inFlight = useRef(false);
  const libraryId = useRef(getVerifiedWorkspaceLibraryId());
  const readRequest = useRef<AbortController>();
  const trackingModel = modelActivity?.state === "running";
  const observed = listeners > 0 || trackingModel || Boolean(status?.model_operation);
  const retry = useCallback(() => setRefresh((value) => value + 1), []);
  const observe = useCallback(() => {
    setListeners((count) => count + 1);
    return () => setListeners((count) => count - 1);
  }, []);

  useEffect(
    () =>
      subscribeToVerifiedLibraryIdentity((id) => {
        if (libraryId.current === id) return;
        const previouslyKnown = libraryId.current !== undefined;
        libraryId.current = id;
        if (!previouslyKnown) return;
        readRequest.current?.abort();
        setStatus(undefined);
        setError("");
        setActionError("");
        retry();
      }),
    [retry],
  );

  useEffect(() => {
    if (!observed || (busy && !trackingModel)) return;
    const controller = new AbortController();
    readRequest.current = controller;
    let timer: number | undefined;
    let retryDelay = STATUS_POLL_MS;
    async function read() {
      if (document.hidden) {
        timer = window.setTimeout(() => void read(), STATUS_POLL_MS);
        return;
      }
      try {
        const next = await fetchSemanticSearchStatus(controller.signal);
        if (controller.signal.aborted) return;
        setStatus(next);
        setError("");
        retryDelay = STATUS_POLL_MS;
        if (
          trackingModel ||
          next.model_operation ||
          (next.enabled && !next.paused && next.state !== "unavailable")
        ) {
          timer = window.setTimeout(
            () => void read(),
            trackingModel || next.model_operation ? 750 : STATUS_POLL_MS,
          );
        }
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(
          failure instanceof Error ? failure.message : "Status konnte nicht geladen werden.",
        );
        timer = window.setTimeout(() => void read(), retryDelay);
        retryDelay = Math.min(retryDelay * 2, MAX_STATUS_RETRY_MS);
      }
    }
    function onVisibilityChange() {
      if (!document.hidden) retry();
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [busy, observed, refresh, retry, trackingModel]);

  const change = async (action: () => Promise<SemanticSearchStatus>, model?: ModelMethod) => {
    if (inFlight.current) return false;
    inFlight.current = true;
    const startingLibrary = libraryId.current;
    readRequest.current?.abort();
    setActionError("");
    setBusy(true);
    if (model) setModelActivity({ method: model, state: "running" });
    try {
      const result = await action();
      readRequest.current?.abort();
      if (!startingLibrary || libraryId.current === startingLibrary) setStatus(result);
      if (model) setModelActivity({ method: model, state: "completed" });
      return true;
    } catch (failure) {
      readRequest.current?.abort();
      const message =
        failure instanceof Error
          ? failure.message
          : "Die Änderung konnte nicht gespeichert werden.";
      if (model) {
        setStatus((current) =>
          current?.model_operation ? { ...current, model_operation: undefined } : current,
        );
        setModelActivity({ method: model, state: "failed", error: message });
      }
      if (!startingLibrary || libraryId.current === startingLibrary) setActionError(message);
      return false;
    } finally {
      inFlight.current = false;
      setBusy(false);
      retry();
    }
  };

  const operation = status?.model_operation;
  const displayedActivity: ModelActivity | undefined = operation
    ? { method: operation.method, state: "running", operation }
    : modelActivity;
  return {
    status,
    error,
    actionError,
    busy: busy || Boolean(operation),
    change,
    retry,
    observe,
    modelActivity: displayedActivity,
  };
}

const SemanticSearchContext = createContext<ReturnType<typeof useSemanticSearchController> | null>(
  null,
);

export function SemanticSearchStatusProvider({ children }: { children: ReactNode }) {
  const controller = useSemanticSearchController();
  return createElement(SemanticSearchContext.Provider, { value: controller }, children);
}

function useSemanticSearchContext() {
  const controller = useContext(SemanticSearchContext);
  if (!controller) throw new Error("SemanticSearchStatusProvider is required");
  return controller;
}

export function useSemanticModelActivity() {
  return useSemanticSearchContext().modelActivity;
}

export function useSemanticSearchStatus(active = true) {
  const { observe, ...state } = useSemanticSearchContext();
  useEffect(() => (active ? observe() : undefined), [active, observe]);
  return state;
}
