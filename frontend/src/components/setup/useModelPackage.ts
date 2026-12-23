import { useEffect, useSyncExternalStore } from "react";
import { API_BASE, readApiError } from "../../utils/api";

export type ModelKind = "face" | "visual";
type ModelPhase =
  "preparing" | "connecting" | "uploading" | "downloading" | "verifying" | "installing";
export type ModelOperation = { id: string; request_id?: string; method: "download" | "file" } & (
  | {
      state: "running";
      phase: ModelPhase;
      received_bytes?: number | null;
      total_bytes?: number | null;
    }
  | { state: "completed"; finished_at: string }
  | { state: "failed"; finished_at: string; error: string }
);

type ModelState = { installed: boolean; operation?: ModelOperation };
type ModelSnapshot = Partial<ModelState> & {
  pending: boolean;
  readError: string;
  actionError: string;
};
const STATUS_ERROR = "Der Modellstatus konnte nicht geladen werden.";

function confirmedInstallation(result: Partial<ModelState>, requestId?: string): boolean {
  return Boolean(
    requestId &&
    result.installed &&
    result.operation?.state === "completed" &&
    result.operation.request_id === requestId,
  );
}

async function request(
  kind: ModelKind,
  action: "" | "/download" | "/import",
  fallback: string,
  init?: RequestInit,
): Promise<ModelState> {
  const response = await fetch(`${API_BASE}/setup/${kind}-model${action}`, init);
  if (!response.ok) throw new Error(await readApiError(response, fallback));
  const result = (await response.json()) as ModelState;
  if (typeof result.installed !== "boolean") throw new Error(fallback);
  return result;
}

// First-run setup, settings, the search dialog and Activities share one reader
// and one writer per model. Closing a view never aborts an accepted install.
function createModelStore(kind: ModelKind) {
  let state: ModelSnapshot = { pending: false, readError: "", actionError: "" };
  let observers = 0;
  let reading: AbortController | undefined;
  let timer: number | undefined;
  let pendingRequestId: string | undefined;
  let ambiguousRequestId: string | undefined;
  const listeners = new Set<() => void>();

  const getSnapshot = () => state;
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  };
  const update = (patch: Partial<ModelSnapshot>) => {
    state = { ...state, ...patch };
    for (const listener of listeners) listener();
  };
  const tracking = () => state.pending || state.operation?.state === "running";
  const stopReading = () => {
    reading?.abort();
    reading = undefined;
    window.clearTimeout(timer);
  };

  const read = async () => {
    window.clearTimeout(timer);
    if (reading || document.hidden) return;
    const requestController = new AbortController();
    reading = requestController;
    try {
      const next = await request(kind, "", STATUS_ERROR, { signal: requestController.signal });
      if (reading !== requestController) return;
      // Do not surface the previous receipt while a new POST is reaching the router.
      const currentReceipt =
        next.operation &&
        (next.operation.id === state.operation?.id ||
          (pendingRequestId && next.operation.request_id === pendingRequestId));
      const operation =
        !state.pending || next.operation?.state === "running" || currentReceipt
          ? next.operation
          : undefined;
      const confirmed = confirmedInstallation(
        { installed: next.installed, operation },
        ambiguousRequestId,
      );
      if (confirmed) ambiguousRequestId = undefined;
      update({
        installed: next.installed,
        operation,
        readError: "",
        actionError: confirmed ? "" : state.actionError,
      });
    } catch (failure) {
      if (reading === requestController) {
        update({
          readError:
            failure instanceof TypeError
              ? STATUS_ERROR
              : failure instanceof Error
                ? failure.message
                : STATUS_ERROR,
        });
      }
    } finally {
      if (reading === requestController) {
        reading = undefined;
        if (tracking()) timer = window.setTimeout(() => void read(), state.readError ? 2500 : 750);
      }
    }
  };

  const retry = () => {
    void read();
  };
  const observe = () => {
    observers += 1;
    if (observers === 1 || !tracking()) retry();
    return () => {
      observers -= 1;
      if (observers === 0 && !tracking()) stopReading();
    };
  };

  const resumeReading = () => {
    if (observers > 0 || tracking()) retry();
  };
  if (typeof window !== "undefined") {
    document.addEventListener("visibilitychange", resumeReading);
    window.addEventListener("online", resumeReading);
  }

  const install = async (file?: File) => {
    if (tracking() || (kind === "face" && !file)) return false;
    stopReading();
    const bytes = globalThis.crypto?.getRandomValues(new Uint8Array(16));
    pendingRequestId =
      bytes && Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    ambiguousRequestId = undefined;
    const headers: Record<string, string> = pendingRequestId
      ? { "X-Model-Setup-Request-Id": pendingRequestId }
      : {};
    update({ pending: true, operation: undefined, readError: "", actionError: "" });
    try {
      const operation = file
        ? request(kind, "/import", "Das Paket konnte nicht importiert werden.", {
            method: "POST",
            headers: {
              ...headers,
              "Content-Type": "application/zip",
              "X-Face-Model-Authorized": "true",
            },
            body: file,
          })
        : request(kind, "/download", "Das Modell konnte nicht heruntergeladen werden.", {
            method: "POST",
            headers: { ...headers, "X-Model-Setup": "1" },
          });
      retry();
      const result = await operation;
      stopReading();
      update({ installed: result.installed });
      return result.installed;
    } catch (failure) {
      const fallback = "Das Modell konnte nicht eingerichtet werden.";
      if (failure instanceof TypeError) {
        if (confirmedInstallation(state, pendingRequestId)) return true;
        ambiguousRequestId = pendingRequestId;
      }
      const actionError =
        failure instanceof TypeError
          ? "Die Verbindung wurde unterbrochen. Prüfe den Modellstatus, bevor du es erneut versuchst."
          : failure instanceof Error
            ? failure.message
            : fallback;
      update({ actionError });
      return false;
    } finally {
      stopReading();
      pendingRequestId = undefined;
      update({ pending: false });
      retry();
    }
  };

  return { getSnapshot, subscribe, observe, retry, install };
}

const stores = { face: createModelStore("face"), visual: createModelStore("visual") };

export function useModelPackage(kind: ModelKind, active = true) {
  const store = stores[kind];
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  useEffect(() => (active ? store.observe() : undefined), [active, store]);
  const { pending, installed, operation, readError, actionError } = snapshot;
  return {
    installed,
    operation,
    readError,
    pending,
    busy: pending || operation?.state === "running",
    error: readError || actionError || (operation?.state === "failed" ? operation.error : ""),
    install: store.install,
    retry: store.retry,
  };
}

export type ModelPackage = ReturnType<typeof useModelPackage>;
