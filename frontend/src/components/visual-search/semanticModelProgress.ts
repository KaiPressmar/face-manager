import type { ModelActivity } from "./useSemanticSearchStatus";

const mb = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });

export function semanticModelProgress(activity: Extract<ModelActivity, { state: "running" }>) {
  const operation = activity.operation;
  if (operation?.phase === "connecting")
    return { text: "Verbindung zur Modellquelle wird aufgebaut …" };
  if (operation?.phase === "installing")
    return { text: "Modellpaket wird geprüft und installiert …" };
  if (operation?.phase === "transferring" && operation.total_bytes > 0) {
    const received = Math.min(operation.total_bytes, Math.max(0, operation.received_bytes));
    const format = (bytes: number) => mb.format(bytes / 1_000_000);
    const verb = activity.method === "download" ? "heruntergeladen" : "übertragen";
    return {
      text: `${format(received)} von ${format(operation.total_bytes)} MB ${verb}`,
      percent: (received * 100) / operation.total_bytes,
    };
  }
  return {
    text:
      activity.method === "download"
        ? "Suchmodell wird heruntergeladen und installiert …"
        : "Modellpaket wird übertragen, geprüft und installiert …",
  };
}
