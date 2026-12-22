import React, { useEffect, useRef, useState } from "react";

type OpenFolderResult = { status: "opened" } | { status: "error"; message: string };

function nativeFolderApi() {
  return (
    window as Window & {
      pywebview?: {
        api?: {
          open_folder?: (path: string, isFile: boolean) => Promise<OpenFolderResult>;
        };
      };
    }
  ).pywebview?.api;
}

export default function OpenPathFolder({
  path,
  isFile = false,
  label = "Ordner öffnen",
  disabled = false,
}: {
  path?: string | null;
  isFile?: boolean;
  label?: string;
  disabled?: boolean;
}) {
  const [available, setAvailable] = useState(() => Boolean(nativeFolderApi()?.open_folder));
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState<{ path: string; message: string } | null>(null);
  const inFlight = useRef(false);

  useEffect(() => {
    if (available) return;
    const updateAvailability = () => setAvailable(Boolean(nativeFolderApi()?.open_folder));
    window.addEventListener("pywebviewready", updateAvailability);
    updateAvailability();
    return () => window.removeEventListener("pywebviewready", updateAvailability);
  }, [available]);

  if (!available || !path?.trim()) return null;

  async function openFolder(target: string) {
    const desktop = nativeFolderApi();
    if (!desktop?.open_folder || inFlight.current) return;
    inFlight.current = true;
    setOpening(true);
    setError(null);
    try {
      const result = await desktop.open_folder(target, isFile);
      if (result.status === "error") setError({ path: target, message: result.message });
    } catch {
      setError({ path: target, message: "Der Dateimanager konnte nicht geöffnet werden." });
    } finally {
      inFlight.current = false;
      setOpening(false);
    }
  }

  return (
    <span className="settings-path-action">
      <button
        type="button"
        className="secondary-button"
        title={path}
        disabled={disabled || opening}
        onClick={() => void openFolder(path)}
      >
        {opening ? "Ordner wird geöffnet …" : label}
      </button>
      {error?.path === path && (
        <span className="settings-feedback settings-feedback--error" role="alert">
          {error.message}
        </span>
      )}
    </span>
  );
}
