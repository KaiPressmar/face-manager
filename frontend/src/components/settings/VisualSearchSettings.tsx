import { useEffect, useState } from "react";
import {
  clearVisualSearchIndex,
  fetchVisualSearchStatus,
  updateVisualSearchSettings,
  visualSearchStateLabels,
  type VisualSearchStatus,
} from "../visual-search/visualSearchApi";

const number = new Intl.NumberFormat("de-DE");

export default function VisualSearchSettings() {
  const [status, setStatus] = useState<VisualSearchStatus>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const watch = status?.enabled && !status.paused;
  const loaded = status !== undefined;

  useEffect(() => {
    if (busy) return;
    const request = new AbortController();
    const load = () => {
      void fetchVisualSearchStatus(request.signal)
        .then((next) => {
          if (!request.signal.aborted) {
            setStatus(next);
            setError("");
          }
        })
        .catch((failure: Error) => {
          if (!request.signal.aborted) setError(failure.message);
        });
    };
    if (refresh > 0 || !loaded) load();
    const timer = watch ? window.setInterval(load, 5000) : undefined;
    return () => {
      request.abort();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [busy, refresh, loaded, watch]);

  const save = async (change: () => Promise<VisualSearchStatus>) => {
    setBusy(true);
    setError("");
    try {
      setStatus(await change());
      setConfirmClear(false);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Die Änderung konnte nicht gespeichert werden.");
    } finally {
      setBusy(false);
    }
  };

  return <section className="settings-card" aria-labelledby="settings-visual-search">
    <h3 id="settings-visual-search" tabIndex={-1} className="settings-card__title">Bildähnlichkeit</h3>
    <p className="settings-card__copy">
      Ermöglicht die Suche mit einem Beispielbild. Beim ersten Einschalten lädt Face Manager einmalig
      das Modell (rund 14 MB). Die Analyse läuft im Hintergrund, Fotos und Index bleiben auf diesem Gerät.
    </p>
    {status ? <>
      <p className="settings-card__copy">
        {visualSearchStateLabels[status.state]}
        {status.enabled && status.total > 0 && ` · ${number.format(status.indexed)} von ${number.format(status.total)} Fotos erfasst`}
      </p>
      <div className="settings-actions">
        <button type="button" className="secondary-button" disabled={busy}
          onClick={() => void save(() => updateVisualSearchSettings({ enabled: !status.enabled }))}>
          {status.enabled ? "Bildsuche deaktivieren" : "Bildsuche aktivieren"}
        </button>
        {status.enabled && <button type="button" className="secondary-button" disabled={busy}
          onClick={() => void save(() => updateVisualSearchSettings({ paused: !status.paused }))}>
          {status.paused ? "Analyse fortsetzen" : "Analyse pausieren"}
        </button>}
        {!confirmClear && <button type="button" className="secondary-button" disabled={busy} onClick={() => setConfirmClear(true)}>
          Bildindex löschen
        </button>}
      </div>
      {confirmClear && <>
        <p className="settings-card__copy">Die gespeicherten Bildmerkmale werden gelöscht. Du kannst die Analyse später neu starten.</p>
        <div className="settings-actions">
          <button type="button" className="secondary-button" disabled={busy} onClick={() => void save(() => clearVisualSearchIndex())}>
            Jetzt löschen
          </button>
          <button type="button" className="secondary-button" disabled={busy} onClick={() => setConfirmClear(false)}>Abbrechen</button>
        </div>
      </>}
    </> : !error && <p role="status">Status wird geladen …</p>}
    {error && <p className="settings-feedback settings-feedback--error" role="alert">
      {error} {!status && <button type="button" className="secondary-button" onClick={() => setRefresh((value) => value + 1)}>
        Erneut versuchen
      </button>}
    </p>}
  </section>;
}
