import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  fetchUpdateDownloadState,
  installDownloadedUpdate,
  openUpdateRelease,
  skipUpdate,
  startUpdateDownload,
  type AvailableUpdate,
  type UpdateDownloadState,
} from "../../utils/api";

import { useModalFocus } from "../../hooks/useModalFocus";
import { useUbuntuUpdateOutcome } from "../../hooks/useUbuntuUpdateOutcome";
import UbuntuUpdateOutcome from "./UbuntuUpdateOutcome";

interface Props {
  update: AvailableUpdate;
  onClose: () => void;
  onSkip: () => void;
}

function formatBytes(value?: number | null): string {
  if (!value) return "0 MB";
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

const UpdateAvailableModal: React.FC<Props> = ({ update, onClose, onSkip }) => {
  const [downloadState, setDownload] = useState<UpdateDownloadState>({ status: "idle" });
  const [confirmInstall, setConfirmInstall] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const downloadRequest = useRef(0);
  const version = update.latest_version ?? "";
  const download = downloadState.version === version ? downloadState : { status: "idle" as const };
  const isLinux = update.build_variant === "linux";
  const canDownload = update.can_install && update.download_available;
  const isDownloading = download.status === "downloading";
  const ubuntuOutcome = useUbuntuUpdateOutcome(isLinux, version);

  useEffect(() => {
    if (!canDownload) return;
    let active = true;
    const request = downloadRequest.current;
    void fetchUpdateDownloadState()
      .then((state) => {
        if (active && request === downloadRequest.current) setDownload(state);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [canDownload, version]);

  useEffect(() => {
    if (!isDownloading) return;
    let active = true;
    let timer: number;
    const poll = async () => {
      try {
        const state = await fetchUpdateDownloadState();
        if (!active) return;
        setDownload(state);
        if (state.status !== "downloading" || state.version !== version) return;
      } catch {
        // Keep polling after transient connection errors.
      }
      if (active) timer = window.setTimeout(poll, 750);
    };
    timer = window.setTimeout(poll, 750);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [isDownloading, version]);

  const dialogRef = useRef<HTMLElement>(null);
  useModalFocus(dialogRef, onClose, !busy);

  const progress = useMemo(() => {
    if (!download.total_bytes || !download.downloaded_bytes) return null;
    return Math.min(100, Math.round((download.downloaded_bytes / download.total_bytes) * 100));
  }, [download.downloaded_bytes, download.total_bytes]);

  const handleDownload = async () => {
    downloadRequest.current += 1;
    setBusy(true);
    setError(null);
    try {
      setDownload(await startUpdateDownload(version));
    } catch (downloadError) {
      setError(downloadError instanceof Error ? downloadError.message : "Download fehlgeschlagen.");
    } finally {
      setBusy(false);
    }
  };

  const handleInstall = async () => {
    setBusy(true);
    setError(null);
    try {
      await installDownloadedUpdate(version);
    } catch (installError) {
      // Revalidation can invalidate a cached installer and make it downloadable again.
      await fetchUpdateDownloadState()
        .then(setDownload)
        .catch(() => undefined);
      setBusy(false);
      setConfirmInstall(false);
      setError(installError instanceof Error ? installError.message : "Update fehlgeschlagen.");
    }
  };

  const handleSkip = async () => {
    setBusy(true);
    setError(null);
    try {
      await skipUpdate(version);
      onSkip();
    } catch (skipError) {
      setError(
        skipError instanceof Error
          ? skipError.message
          : "Version konnte nicht übersprungen werden.",
      );
      setBusy(false);
    }
  };

  const handleOpenRelease = async () => {
    setError(null);
    try {
      await openUpdateRelease(version);
    } catch (openError) {
      setError(
        openError instanceof Error ? openError.message : "Die GitHub-Seite ist nicht verfügbar.",
      );
    }
  };

  return (
    <div
      className="modal-backdrop update-modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        ref={dialogRef}
        tabIndex={-1}
        className="update-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="update-title"
      >
        <header className="update-modal__header">
          <div>
            <span className="update-modal__eyebrow">Neue Version verfügbar</span>
            <h2 id="update-title">Face Manager {version}</h2>
            <p>
              Installiert: Version {update.current_version}
              {update.build_variant && ` · Ausgabe für ${update.build_variant.toUpperCase()}`}
            </p>
          </div>
          <button
            type="button"
            className="modal-close-button"
            onClick={onClose}
            aria-label="Update-Hinweis schließen"
          >
            ×
          </button>
        </header>

        <div className="update-modal__content">
          {(update.sections ?? []).map((section) => (
            <section className="whats-new-section" key={section.title}>
              <h3>{section.title}</h3>
              <ul>
                {section.items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </section>
          ))}

          {download.status === "downloading" && (
            <div className="update-download" role="status">
              <div>
                <strong>Update wird heruntergeladen…</strong>
                <span>
                  {progress === null ? formatBytes(download.downloaded_bytes) : `${progress} %`}
                </span>
              </div>
              <progress
                value={download.downloaded_bytes ?? 0}
                max={download.total_bytes ?? undefined}
              />
            </div>
          )}
          {download.status === "ready" && (
            <div className="update-download update-download--ready" role="status">
              <strong>Update vollständig heruntergeladen und geprüft</strong>
              <span>
                {download.installer_name} · {formatBytes(download.total_bytes)}
              </span>
            </div>
          )}
          {(error || (download.status === "error" && download.error)) && (
            <div className="update-modal__error" role="alert">
              {error || download.error}
            </div>
          )}
          <UbuntuUpdateOutcome result={ubuntuOutcome} />

          {confirmInstall && (
            <div className="update-confirm">
              <strong>Update jetzt starten?</strong>
              <p>
                {isLinux
                  ? "Face Manager wird geschlossen. Folge anschließend den Anweisungen im Ubuntu-Terminal. Ubuntu kann dich nach deinem Administratorkennwort fragen."
                  : "Face Manager wird geschlossen und die Installation geöffnet. Da die Installationsdatei noch nicht digital signiert ist, kann Windows weiterhin eine Sicherheitswarnung anzeigen."}
              </p>
              <div className="update-confirm__actions">
                <button
                  type="button"
                  className="settings-text-button"
                  onClick={() => setConfirmInstall(false)}
                  disabled={busy}
                >
                  Abbrechen
                </button>
                <button
                  type="button"
                  className="primary-button"
                  onClick={handleInstall}
                  disabled={busy}
                >
                  {busy ? "Wird gestartet…" : "Face Manager schließen und installieren"}
                </button>
              </div>
            </div>
          )}
        </div>

        {!confirmInstall && (
          <footer className="update-modal__footer">
            <div className="update-modal__secondary-actions">
              <button
                type="button"
                className="settings-text-button"
                onClick={handleSkip}
                disabled={busy || download.status === "downloading"}
              >
                Diese Version überspringen
              </button>
              <button type="button" className="settings-text-button" onClick={onClose}>
                Später
              </button>
              <button type="button" className="settings-text-button" onClick={handleOpenRelease}>
                GitHub öffnen
              </button>
            </div>
            {canDownload ? (
              download.status === "ready" ? (
                <button
                  type="button"
                  className="primary-button"
                  onClick={() => setConfirmInstall(true)}
                >
                  Update installieren
                </button>
              ) : (
                <button
                  type="button"
                  className="primary-button"
                  onClick={handleDownload}
                  disabled={busy || isDownloading}
                >
                  {isDownloading
                    ? "Download läuft…"
                    : download.status === "error"
                      ? "Erneut herunterladen"
                      : "Update herunterladen"}
                </button>
              )
            ) : (
              <span className="update-modal__availability">
                {isLinux && update.download_available
                  ? "Lade das Ubuntu-Paket auf GitHub herunter. Schließe Face Manager vor der Installation über APT."
                  : "Öffne die Release-Seite für die Downloads zu dieser Version."}
              </span>
            )}
          </footer>
        )}
      </section>
    </div>
  );
};

export default UpdateAvailableModal;
