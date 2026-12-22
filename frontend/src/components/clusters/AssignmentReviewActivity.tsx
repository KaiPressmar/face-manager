import { createContext, useContext, type ReactNode } from "react";
import { useVerifiedActivitySnapshot } from "../../hooks/useVerifiedActivitySnapshot";
import { API_BASE, requestJson } from "../../utils/api";
import type { ClustersEvent } from "../../utils/events";
import { countWithLabel } from "../../utils/germanFormatting";

interface AssignmentReviewSnapshot {
  library_id: string;
  phase: "idle" | "waiting" | "running";
  checked_faces: number;
}

export const ASSIGNMENT_REVIEW_ACTIVITY_ID = "library:assignment-review";
const ActivityContext = createContext<AssignmentReviewSnapshot | undefined>(undefined);

export function assignmentReviewActivityLabel(snapshot: AssignmentReviewSnapshot) {
  const phase =
    snapshot.phase === "running"
      ? "Gesichter werden auf mögliche Fehler geprüft."
      : snapshot.checked_faces > 0
        ? "Weitere Gesichter stehen zur Prüfung an."
        : "Die Prüfung steht noch aus.";
  return snapshot.checked_faces > 0
    ? `${phase} ${countWithLabel(snapshot.checked_faces, "Gesicht geprüft", "Gesichter geprüft")}.`
    : phase;
}

export function AssignmentReviewActivityProvider({ children }: { children: ReactNode }) {
  const snapshot = useVerifiedActivitySnapshot(
    (signal) =>
      requestJson<AssignmentReviewSnapshot>(
        `${API_BASE}/assignment-review/activity`,
        { signal },
        "Der Stand der Prüfung konnte nicht geladen werden.",
      ),
    (activity) => activity.phase !== "idle",
    {
      topics: ["assignment-review", "clusters"],
      shouldReload: (topic, event: ClustersEvent | undefined) =>
        topic === "assignment-review" ||
        !["background_progress", "library_identity"].includes(event?.reason ?? ""),
    },
  );
  return (
    <ActivityContext.Provider value={snapshot?.phase === "idle" ? undefined : snapshot}>
      {children}
    </ActivityContext.Provider>
  );
}

export function useAssignmentReviewActivity() {
  return useContext(ActivityContext);
}
