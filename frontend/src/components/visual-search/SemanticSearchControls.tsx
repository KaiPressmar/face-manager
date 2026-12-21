import { useState } from "react";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import {
  clearSemanticSearchIndex, downloadSemanticSearchModel, installSemanticSearchModel, updateSemanticSearch,
} from "./semanticSearchApi";
import { useSemanticSearchStatus } from "./useSemanticSearchStatus";
import { visualSearchStatusLabel } from "./visualSearchApi";
import "./visual-search.css";

const number = new Intl.NumberFormat("de-DE");

export default function SemanticSearchControls({ state, allowClear = false }: {
  state: ReturnType<typeof useSemanticSearchStatus>;
  allowClear?: boolean;
}) {
  const { status, error, actionError, busy, change, retry } = state;
  const [file, setFile] = useState<File>();
  const [confirmClear, setConfirmClear] = useState(false);
  const [modelBusy, setModelBusy] = useState<"download" | "file">();
  const install = async (method: "download" | "file") => {
    const action = method === "download" ? downloadSemanticSearchModel : file ? () => installSemanticSearchModel(file) : undefined;
    if (!action) return;
    setModelBusy(method);
    try {
      if (await change(action)) {
        setFile(undefined);
      }
    } finally {
      setModelBusy(undefined);
    }
  };
  const modelSize = status && number.format(Math.round(status.model_bytes / 1_000_000));
  const modelSetup = status && <div className="visual-search-dialog__setup">
    <p>Einmaliger Download von GitHub: {modelSize} MB. Die Fotos bleiben auf dem Face-Manager-Rechner.</p>
    <p>Suchmodell: <a href="https://huggingface.co/google/siglip2-base-patch16-224" target="_blank" rel="noreferrer">Google SigLIP 2 (Apache 2.0)</a>.</p>
    <div className="settings-actions">
      <button type="button" className="secondary-button" disabled={busy} onClick={() => void install("download")}>Modell herunterladen und installieren</button>
    </div>
    {modelBusy && <p role="status">{modelBusy === "download" ? "Modellpaket wird heruntergeladen und installiert …"
      : "Modellpaket wird geprüft und installiert …"}</p>}
    <details>
      <summary>Modellpaket manuell installieren</summary>
      <p>Falls der direkte Download nicht klappt, kannst du das <a href={status.model_download_url}
        target="_blank" rel="noreferrer">passende ZIP-Paket von GitHub laden</a> (auch an einem anderen Rechner).
        Wähle die Datei hier aus, ohne sie zu entpacken.</p>
      <label>Modellpaket (ZIP) <input type="file" accept=".zip,application/zip" disabled={busy}
        onChange={(event) => setFile(event.currentTarget.files?.[0])} /></label>
      <button type="button" className="secondary-button" disabled={!file?.size || busy}
        onClick={() => void install("file")}>Modellpaket installieren</button>
    </details>
  </div>;
  return <>
    {error && <p role="alert">{error}{" "}
      <button type="button" className="secondary-button" onClick={retry}>Status erneut laden</button>
    </p>}
    {actionError && <p role="alert">{actionError}</p>}
    {!status && !error && <p role="status">Die Inhaltssuche wird geladen …</p>}
    {status && !status.model_installed && <>
      {status.model_health === "damaged" && <p role="alert">Das Suchmodell ist beschädigt. Installiere das Modellpaket erneut.</p>}
      {modelSetup}
    </>}
    {status?.model_installed && <>
      <p>{modelSize} MB Modell · {status.enabled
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
