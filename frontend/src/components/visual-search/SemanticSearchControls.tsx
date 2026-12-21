import LoadingStatus from "../shared/LoadingStatus";
import { useState } from "react";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import { showActivity } from "../import/activityNavigation";
import SemanticModelActivity from "./SemanticModelActivity";
import { clearSemanticSearchIndex, downloadSemanticSearchModel, installSemanticSearchModel, updateSemanticSearch } from "./semanticSearchApi";
import { useSemanticSearchStatus } from "./useSemanticSearchStatus";
import { visualSearchStatusLabel } from "./visualSearchApi";
import "./visual-search.css";

const number = new Intl.NumberFormat("de-DE");

export default function SemanticSearchControls({ state, allowClear = false, onLeave }: {
  state: ReturnType<typeof useSemanticSearchStatus>;
  allowClear?: boolean;
  onLeave?: () => void;
}) {
  const { status, error, actionError, busy, change, retry, modelActivity } = state;
  const [file, setFile] = useState<File>();
  const [confirmClear, setConfirmClear] = useState(false);
  const install = async (method: "download" | "file") => {
    const action = method === "download" ? downloadSemanticSearchModel : file ? () => installSemanticSearchModel(file) : undefined;
    if (!action) return;
    if (await change(action, method)) setFile(undefined);
  };
  const modelSetup = status && <div className="visual-search-dialog__setup">
    <p>Das geprüfte SigLIP-2-Modellpaket ist {number.format(Math.round(status.model_bytes / 1_000_000))} MB groß.
      Die Analyse läuft auf diesem Gerät.</p>
    <div className="settings-actions">
      <button type="button" className="secondary-button" disabled={busy} onClick={() => void install("download")}>Modell herunterladen und installieren</button>
    </div>
    <label>Modellpaket (ZIP) <input type="file" accept=".zip,application/zip" disabled={busy}
      onChange={(event) => setFile(event.currentTarget.files?.[0])} /></label>
    <button type="button" className="secondary-button" disabled={!file?.size || busy}
      onClick={() => void install("file")}>Modellpaket installieren</button>
  </div>;
  return <>
    {error && <p role="alert">{error}{" "}
      <button type="button" className="secondary-button" onClick={retry}>Status erneut laden</button>
    </p>}
    {actionError && <p role="alert">{actionError}</p>}
    <SemanticModelActivity activity={modelActivity} />
    {modelActivity?.state === "running" && <button type="button" className="secondary-button" onClick={() => {
      onLeave?.();
      showActivity("library:semantic-model");
    }}>In Aktivitäten ansehen</button>}
    {!status && !error && <LoadingStatus>Die Inhaltssuche wird geladen …</LoadingStatus>}
    {status && !status.model_installed && <>
      {status.model_health === "damaged" && <p role="alert">Das Suchmodell ist beschädigt. Installiere das Modellpaket erneut.</p>}
      {modelSetup}
    </>}
    {status?.model_installed && <>
      <p>{number.format(Math.round(status.model_bytes / 1_000_000))} MB Modell · {status.enabled
        ? `${number.format(status.indexed)} von ${number.format(status.total)} Fotos erfasst` : "Inhaltssuche ausgeschaltet"}</p>
      {status.enabled && <p role="status">{visualSearchStatusLabel(status)}</p>}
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
      <details>
        <summary>Modell reparieren</summary>
        {modelSetup}
      </details>
    </>}
    {confirmClear && <ConfirmActionDialog title="Inhaltsindex löschen?" confirmLabel="Inhaltsindex löschen"
      onClose={() => setConfirmClear(false)} onConfirm={async () => {
        if (!await change(clearSemanticSearchIndex)) throw new Error("Der Inhaltsindex konnte nicht gelöscht werden.");
      }}>
      Die lokal gespeicherten Merkmale für die Inhaltssuche werden gelöscht.
    </ConfirmActionDialog>}
  </>;
}
