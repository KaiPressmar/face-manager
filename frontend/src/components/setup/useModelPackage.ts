import { useEffect, useRef, useState } from "react";
import { API_BASE, readApiError } from "../../utils/api";

type ModelKind = "face" | "visual";
type ModelState = { installed: boolean };

async function request(kind: ModelKind, action: "" | "/download" | "/import", fallback: string, init?: RequestInit): Promise<ModelState> {
  const response = await fetch(`${API_BASE}/setup/${kind}-model${action}`, init);
  if (!response.ok) throw new Error(await readApiError(response, fallback));
  const result = await response.json() as ModelState;
  if (typeof result.installed !== "boolean") throw new Error(fallback);
  return result;
}

export function useModelPackage(kind: ModelKind) {
  const [installed, setInstalled] = useState<boolean>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const reading = useRef<AbortController>();
  const writing = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    reading.current = controller;
    setError("");
    void request(kind, "", "Der Modellstatus konnte nicht geladen werden.", { signal: controller.signal }).then(
      (status) => { if (!controller.signal.aborted) setInstalled(status.installed); },
      (failure: Error) => { if (!controller.signal.aborted) setError(failure.message); },
    );
    return () => controller.abort();
  }, [kind, refresh]);

  const install = async (file?: File) => {
    if (writing.current || (kind === "face" && !file)) return false;
    writing.current = true;
    reading.current?.abort();
    setBusy(true);
    setError("");
    try {
      const status = file ? await request(kind, "/import", "Das Paket konnte nicht importiert werden.", {
        method: "POST",
        headers: { "Content-Type": "application/zip", "X-Face-Model-Authorized": "true" },
        body: file,
      }) : await request(kind, "/download", "Das Modell konnte nicht heruntergeladen werden.", {
        method: "POST",
        headers: { "X-Model-Setup": "1" },
      });
      setInstalled(status.installed);
      return status.installed;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Das Modell konnte nicht eingerichtet werden.");
      return false;
    } finally {
      writing.current = false;
      setBusy(false);
    }
  };

  return { installed, busy, error, install, retry: () => setRefresh((value) => value + 1) };
}

export type ModelPackage = ReturnType<typeof useModelPackage>;
