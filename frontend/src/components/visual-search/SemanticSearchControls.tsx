import { useState } from "react";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import { clearSemanticSearchIndex, installSemanticSearchModel, updateSemanticSearch } from "./semanticSearchApi";
import { useSemanticSearchStatus } from "./useSemanticSearchStatus";
import { visualSearchStateLabels } from "./visualSearchApi";
import "./visual-search.css";

const number = new Intl.NumberFormat("de-DE");

export default function SemanticSearchControls({ state, allowClear = false }: {
  state: ReturnType<typeof useSemanticSearchStatus>;
  allowClear?: boolean;
}) {
  const { status, error, busy, change, retry } = state;
  const [file, setFile] = useState<File>();
  const [confirmClear, setConfirmClear] = useState(false);
  return <>
    {error && <p role="alert">{error}{" "}
      <button type="button" className="secondary-button" onClick={retry}>Status erneut laden</button>
    </p>}
    {!status && !error && <p role="status">Die Inhaltssuche wird geladen …</p>}
    {status && !status.model_installed && <div className="visual-search-dialog__setup">
      <p>Installiere das geprüfte SigLIP-2-Modellpaket (ZIP, rund 377 MB). Die Analyse läuft auf diesem Gerät.</p>
      <label>Modellpaket (ZIP) <input type="file" accept=".zip,application/zip" disabled={busy}
        onChange={(event) => setFile(event.currentTarget.files?.[0])} /></label>
      <button type="button" className="secondary-button" disabled={!file?.size || busy}
        onClick={() => {
          if (!file) return;
          void change(() => installSemanticSearchModel(file));
        }}>Modellpaket installieren</button>
      {busy && <p role="status">Modellpaket wird geprüft und installiert …</p>}
    </div>}
    {status?.model_installed && <>
      <p>{number.format(Math.round(status.model_bytes / 1_000_000))} MB Modell · {status.enabled
        ? `${number.format(status.indexed)} von ${number.format(status.total)} Fotos erfasst` : "Inhaltssuche ausgeschaltet"}</p>
      {status.enabled && <p role="status">{visualSearchStateLabels[status.state]}</p>}
      <div className="settings-actions">
        <button type="button" className="secondary-button" disabled={busy}
          onClick={() => void change(() => updateSemanticSearch({ enabled: !status.enabled }))}>
          {status.enabled ? "Inhaltssuche deaktivieren" : "Inhaltssuche aktivieren"}
        </button>
        {status.enabled && <button type="button" className="secondary-button" disabled={busy}
          onClick={() => void change(() => updateSemanticSearch({ paused: !status.paused }))}>
          {status.paused ? "Inhaltsanalyse fortsetzen" : "Inhaltsanalyse pausieren"}
        </button>}
        {allowClear && <button type="button" className="secondary-button" disabled={busy || status.indexed === 0}
          onClick={() => setConfirmClear(true)}>Inhaltsindex löschen</button>}
      </div>
    </>}
    {confirmClear && <ConfirmActionDialog title="Inhaltsindex löschen?" confirmLabel="Inhaltsindex löschen"
      onClose={() => setConfirmClear(false)} onConfirm={async () => {
        if (!await change(clearSemanticSearchIndex)) throw new Error("Der Inhaltsindex konnte nicht gelöscht werden.");
      }}>
      Die lokal gespeicherten Merkmale für die Inhaltssuche werden gelöscht.
    </ConfirmActionDialog>}
  </>;
}
