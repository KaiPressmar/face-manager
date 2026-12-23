import type { BackgroundTaskView } from "../import/activityTaskView";
import { navigationHash } from "../../utils/navigation";
import {
  type ModelKind,
  type ModelOperation,
  type ModelPackage,
  useModelPackage,
} from "./useModelPackage";

const title: Record<ModelKind, string> = {
  face: "Modell für Gesichtserkennung",
  visual: "Modell für ähnliche Fotos",
};
const runningLabels = {
  preparing: "Modelleinrichtung wird vorbereitet …",
  connecting: "Verbindung zur Modellquelle wird aufgebaut …",
  uploading: "Modellpaket wird übertragen …",
  downloading: "Modell wird heruntergeladen …",
  verifying: "Modellpaket wird geprüft …",
  installing: "Modell wird installiert …",
};
const number = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });

export const modelPackageActivityId = (operation: ModelOperation) =>
  `model-package:${operation.id}`;

export function modelPackageProgress(operation: Extract<ModelOperation, { state: "running" }>) {
  const label = runningLabels[operation.phase] ?? "Modell wird eingerichtet …";
  const { received_bytes: received, total_bytes: total } = operation;
  if (
    (operation.phase !== "uploading" && operation.phase !== "downloading") ||
    received == null ||
    received < 0
  ) {
    return { label, transfer: undefined, percent: null };
  }
  const suffix = operation.phase === "uploading" ? "übertragen" : "heruntergeladen";
  const reference = total ?? received;
  const [scale, unit]: [number, string] =
    reference >= 1_000_000 ? [1_000_000, "MB"] : reference >= 1000 ? [1000, "kB"] : [1, "Byte"];
  if (total != null && total > 0 && received <= total) {
    return {
      label,
      transfer: `${number.format(received / scale)} von ${number.format(total / scale)} ${unit} ${suffix}`,
      percent: (received * 100) / total,
    };
  }
  return {
    label,
    transfer: received > 0 ? `${number.format(received / scale)} ${unit} ${suffix}` : undefined,
    percent: null,
  };
}

function modelPackageTask(kind: ModelKind, model: ModelPackage): BackgroundTaskView | null {
  const operation = model.operation;
  if (!operation) return null;
  const running = operation.state === "running";
  const unknown = running && Boolean(model.readError);
  const progress = running && !unknown ? modelPackageProgress(operation) : undefined;
  return {
    id: modelPackageActivityId(operation),
    sourceId: operation.id,
    kind: "library",
    title: title[kind],
    controlState: unknown ? "queued" : running ? "running" : "terminal",
    status: unknown
      ? "Stand unbekannt"
      : running
        ? "In Arbeit"
        : operation.state === "completed"
          ? "Installiert"
          : "Nicht abgeschlossen",
    tone: unknown ? "attention" : running ? "active" : operation.state,
    animateUnknownProgress: true,
    summary: unknown
      ? "Der Modellstatus konnte nicht geladen werden."
      : progress
        ? progress.label
        : operation.state === "completed"
          ? "Das Modell ist installiert."
          : "Öffne die Modelleinstellungen für den nächsten Schritt.",
    error: operation.state === "failed" ? operation.error : undefined,
    progress: progress?.percent ?? null,
    progressDetail: progress?.transfer,
    elapsedSeconds: null,
    etaSeconds: null,
    finishedAt: running ? null : operation.finished_at,
    details: {
      href: navigationHash({ page: "settings", settingsSection: "modelle" }),
      label: "Modelleinstellungen öffnen",
    },
  };
}

export function useModelPackageActivities(active: boolean): BackgroundTaskView[] {
  const face = useModelPackage("face", active);
  const visual = useModelPackage("visual", active);
  return [modelPackageTask("face", face), modelPackageTask("visual", visual)].filter(
    (row) => row !== null,
  );
}
