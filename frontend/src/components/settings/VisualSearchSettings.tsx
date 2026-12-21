import { useState } from "react";
import {
  clearVisualSearchIndex,
  updateVisualSearchSettings,
  visualSearchStatusLabel,
  type VisualSearchStatus,
} from "../visual-search/visualSearchApi";

import { useVisualIndexStatus } from "../visual-search/VisualIndexStatus";
import LoadingStatus from "../shared/LoadingStatus";

const number = new Intl.NumberFormat("de-DE");

export default function VisualSearchSettings() {
  const { status, error, busy, change, refresh } = useVisualIndexStatus();
  const [actionError, setActionError] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);

  const save = async (action: () => Promise<VisualSearchStatus>) => {
    setActionError("");
    try {
      if (await change(action)) setConfirmClear(false);
    } catch (failure) {
      setActionError(failure instanceof Error ? failure.message : "Die Änderung konnte nicht gespeichert werden.");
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
        {visualSearchStatusLabel(status)}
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
    </> : !error && <LoadingStatus>Bildähnlichkeit wird geladen …</LoadingStatus>}
    {actionError && <p className="settings-feedback settings-feedback--error" role="alert">{actionError}</p>}
    {error && <p className="settings-feedback settings-feedback--error" role="alert">
      {error} {!status && <button type="button" className="secondary-button" onClick={refresh}>
        Erneut versuchen
      </button>}
    </p>}
  </section>;
}
