import { useRef, useState } from "react";
import { showActivity } from "../import/activityNavigation";
import LoadingStatus from "../shared/LoadingStatus";
import { modelPackageActivityId, modelPackageProgress } from "./modelPackageActivity";
import type { ModelPackage } from "./useModelPackage";
import "./model-setup.css";

function PackageStatus({ model, onLeave }: { model: ModelPackage; onLeave?: () => void }) {
  const operation = model.operation;
  const progress =
    operation?.state === "running" && !model.readError
      ? modelPackageProgress(operation)
      : undefined;
  return (
    <>
      {model.error && (
        <p role="alert">
          {model.error}{" "}
          {(model.installed === undefined || model.readError) && (
            <button type="button" className="secondary-button" onClick={model.retry}>
              Status erneut laden
            </button>
          )}
        </p>
      )}
      {progress && (
        <>
          <LoadingStatus>{progress.label}</LoadingStatus>
          {progress.transfer && <p>{progress.transfer}</p>}
          {progress.percent !== null && (
            <progress max={100} value={progress.percent} aria-label="Modellübertragung" />
          )}
        </>
      )}
      {model.pending && !operation && !model.error && (
        <LoadingStatus>Modelleinrichtung wird gestartet …</LoadingStatus>
      )}
      {model.installed === undefined && !model.busy && !model.error && (
        <LoadingStatus>Modellstatus wird geprüft …</LoadingStatus>
      )}
      {model.installed && !model.busy && <p role="status">Modell installiert.</p>}
      {operation?.state === "running" && (
        <button
          type="button"
          className="secondary-button"
          onClick={() => {
            onLeave?.();
            showActivity(modelPackageActivityId(operation));
          }}
        >
          In Aktivitäten ansehen
        </button>
      )}
    </>
  );
}

export function FaceModelSetup({
  model,
  allowReplacement = false,
  onLeave,
}: {
  model: ModelPackage;
  allowReplacement?: boolean;
  onLeave?: () => void;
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

  const fileControls = (
    <>
      <p>
        Wähle dein berechtigt bezogenes ZIP-Paket aus, ohne es zu entpacken.
        {model.installed &&
          " Wenn die Gesichtserkennung bereits läuft, starte Face Manager danach neu."}
      </p>
      <div className="model-package-fields">
        <label>
          Gesichtsmodell (ZIP){" "}
          <input
            ref={input}
            type="file"
            accept=".zip,application/zip"
            disabled={model.busy}
            onChange={(event) => {
              setFile(event.currentTarget.files?.[0]);
              setAuthorized(false);
            }}
          />
        </label>
        <label className="model-package-fields__check">
          <input
            type="checkbox"
            checked={authorized}
            disabled={model.busy}
            onChange={(event) => setAuthorized(event.currentTarget.checked)}
          />
          Ich bin zur vorgesehenen Nutzung berechtigt.
        </label>
        <div>
          <button
            type="button"
            className="secondary-button"
            disabled={!file?.size || !authorized || model.busy}
            onClick={() => void importFile()}
          >
            Gesichtsmodell importieren
          </button>
        </div>
      </div>
    </>
  );

  return (
    <>
      <PackageStatus model={model} onLeave={onLeave} />
      {model.installed === false && (
        <>
          <p>
            Für die Gesichtsanalyse neuer Fotos wird <code>buffalo_l</code> benötigt. Die
            öffentliche Freigabe von{" "}
            <a
              href="https://github.com/deepinsight/insightface#license"
              target="_blank"
              rel="noreferrer"
            >
              InsightFace
            </a>{" "}
            gilt nur für nichtkommerzielle Forschung. Für private Fotoverwaltung brauchst du eine
            eigene Freigabe.{" "}
            <a href="mailto:recognition-oss-pack@insightface.ai">
              Freigabe und Paket bei InsightFace anfragen
            </a>
            .
          </p>
        </>
      )}
      {canImport &&
        (model.installed ? (
          <details className="model-package-import">
            <summary>Berechtigtes ZIP-Paket importieren</summary>
            {fileControls}
          </details>
        ) : (
          fileControls
        ))}
    </>
  );
}

export function VisualModelSetup({
  model,
  showInstalled = true,
  onInstalled,
  onLeave,
}: {
  model: ModelPackage;
  showInstalled?: boolean;
  onInstalled?: () => void;
  onLeave?: () => void;
}) {
  if (model.installed && showInstalled === false) return null;
  return (
    <>
      <PackageStatus model={model} onLeave={onLeave} />
      {model.installed === false && (
        <>
          <p>
            Einmaliger Download: etwa 14 MB. Modell:{" "}
            <a
              href="https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.mobilenet_v2.html"
              target="_blank"
              rel="noreferrer"
            >
              MobileNetV2 von TorchVision
            </a>
            .{" "}
            <a
              href="https://docs.pytorch.org/vision/stable/models.html#general-information-on-pre-trained-weights"
              target="_blank"
              rel="noreferrer"
            >
              Hinweise zu den Gewichten
            </a>
            .
          </p>
          <button
            type="button"
            className="secondary-button"
            disabled={model.busy}
            onClick={async () => {
              if (await model.install()) onInstalled?.();
            }}
          >
            Modell für ähnliche Fotos herunterladen
          </button>
        </>
      )}
    </>
  );
}
