import { useRef, useState } from "react";
import LoadingStatus from "../shared/LoadingStatus";
import type { ModelPackage } from "./useModelPackage";
import "./model-setup.css";

function PackageStatus({ model }: { model: ModelPackage }) {
  return <>
    {model.error && <p role="alert">
      {model.error}{" "}
      {model.installed === undefined && <button type="button" className="secondary-button" onClick={model.retry}>
        Status erneut laden
      </button>}
    </p>}
    {model.installed === undefined && !model.error && <LoadingStatus>Modellstatus wird geprüft …</LoadingStatus>}
    {model.installed && <p role="status">Modell installiert.</p>}
  </>;
}

export function FaceModelSetup({ model, collapsible = false, allowReplacement = false }: {
  model: ModelPackage;
  collapsible?: boolean;
  allowReplacement?: boolean;
}) {
  const [authorized, setAuthorized] = useState(false);
  const [file, setFile] = useState<File>();
  const input = useRef<HTMLInputElement>(null);
  const canImport = model.installed === false || (model.installed === true && allowReplacement);

  const importFile = async () => {
    if (!file?.size || !authorized) return;
    if (await model.install(file)) {
      if (input.current) input.current.value = "";
      setFile(undefined);
      setAuthorized(false);
    }
  };

  const fileControls = <>
      <p>Wenn du für deine Nutzung berechtigt bist, kannst du dein lokales ZIP-Paket hier importieren.
        {model.installed && " Wenn die Gesichtserkennung bereits läuft, starte Face Manager danach neu."}</p>
      <div className="model-package-fields">
        <label>Gesichtsmodell (ZIP) <input ref={input} type="file" accept=".zip,application/zip" disabled={model.busy}
          onChange={(event) => {
            setFile(event.currentTarget.files?.[0]);
            setAuthorized(false);
          }} /></label>
        <label className="model-package-fields__check">
          <input type="checkbox" checked={authorized} disabled={model.busy}
            onChange={(event) => setAuthorized(event.currentTarget.checked)} />
          Ich bin zur vorgesehenen Nutzung berechtigt.
        </label>
        <div>
          <button type="button" className="secondary-button" disabled={!file?.size || !authorized || model.busy}
            onClick={() => void importFile()}>Gesichtsmodell importieren</button>
        </div>
      </div>
      {model.busy && <LoadingStatus>Gesichtsmodell wird geprüft und installiert …</LoadingStatus>}
  </>;

  return <>
    <PackageStatus model={model} />
    {model.installed === false && <>
      <p>Für die Gesichtsanalyse neuer Fotos wird <code>buffalo_l</code> benötigt.
        Die öffentliche Freigabe von{" "}
        <a href="https://github.com/deepinsight/insightface#license" target="_blank" rel="noreferrer">InsightFace</a>{" "}
        gilt nur für nichtkommerzielle Forschung. Face Manager lädt das Modell nicht herunter.</p>
    </>}
    {canImport && (
      collapsible || model.installed ? <details className="model-package-import">
        <summary>Berechtigtes ZIP-Paket importieren</summary>
        {fileControls}
      </details> : fileControls
    )}
  </>;
}

export function VisualModelSetup({ model, showInstalled = true, onInstalled }: {
  model: ModelPackage;
  showInstalled?: boolean;
  onInstalled?: () => void;
}) {
  if (model.installed && showInstalled === false) return null;
  return <>
    <PackageStatus model={model} />
    {model.installed === false && <>
      <p>Einmaliger Download: etwa 14 MB. Modell:{" "}
        <a href="https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.mobilenet_v2.html"
          target="_blank" rel="noreferrer">MobileNetV2 von TorchVision</a>.{" "}
        <a href="https://docs.pytorch.org/vision/stable/models.html#general-information-on-pre-trained-weights"
          target="_blank" rel="noreferrer">Hinweise zu den Gewichten</a>.</p>
      <button type="button" className="secondary-button" disabled={model.busy}
        onClick={async () => { if (await model.install()) onInstalled?.(); }}>Modell für ähnliche Fotos herunterladen</button>
      {model.busy && <LoadingStatus>Modell für ähnliche Fotos wird heruntergeladen …</LoadingStatus>}
    </>}
  </>;
}
