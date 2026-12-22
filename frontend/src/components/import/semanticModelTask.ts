import { navigationHash } from "../../utils/navigation";
import type { useSemanticModelActivity } from "../visual-search/useSemanticSearchStatus";
import { semanticModelProgress } from "../visual-search/semanticModelProgress";
import type { BackgroundTaskView } from "./activityTaskView";

export function semanticModelTask(
  activity: ReturnType<typeof useSemanticModelActivity>,
): BackgroundTaskView | null {
  if (!activity) return null;
  const running = activity.state === "running";
  const progress = running ? semanticModelProgress(activity) : undefined;
  const failed = activity.state === "failed";
  return {
    id: "library:semantic-model",
    sourceId: "semantic-model",
    kind: "library",
    controlState: running ? "running" : "terminal",
    title: "Suchmodell für Inhaltssuche",
    status: running ? "In Arbeit" : failed ? "Nicht abgeschlossen" : "Installiert",
    animateUnknownProgress: true,
    summary:
      progress?.text ??
      (failed
        ? "Du kannst die Installation in den Einstellungen erneut starten."
        : "Das Suchmodell ist installiert."),
    error: failed ? activity.error : undefined,
    tone: running ? "active" : failed ? "failed" : "completed",
    progress: progress?.percent ?? null,
    etaSeconds: null,
    elapsedSeconds: null,
    finishedAt: null,
    details: {
      href: navigationHash({ page: "settings", settingsSection: "inhaltssuche" }),
      label: "Inhaltssuche in den Einstellungen ansehen",
    },
  };
}
