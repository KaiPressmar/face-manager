import type { AppPage, ReviewView } from "../../utils/navigation";

// Warming a module must never mount a page, access its data or change history.
// The browser reuses the same module request for the subsequent React.lazy call.
export const workspaceModules = {
  directory: () => import("../clusters/PersonDirectory"),
  review: () => import("../clusters/ClusterPage"),
  assignments: () => import("../clusters/AssignmentReview"),
  settings: () => import("../settings/SettingsPage"),
  renaming: () => import("../renaming/ImageRenamePage"),
  map: () => import("../map/MapPage"),
};

export function preloadWorkspace(page: AppPage, view?: ReviewView) {
  if (page === "people" || page === "albums") return;
  const key =
    page !== "review" ? page : view === "assignments" || view === "directory" ? view : "review";
  // A speculative failure is handled by the route's error boundary on actual navigation.
  void workspaceModules[key]().catch(() => undefined);
}
