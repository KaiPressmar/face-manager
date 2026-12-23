import { useSyncExternalStore } from "react";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToVerifiedLibraryIdentity,
} from "../../utils/events";
import { navigationHash, type NavigationEntry } from "../../utils/navigation";
import type { BackgroundTaskView } from "./activityTaskView";

interface OperationOptions {
  title: string;
  // No summary means there is no observable work yet (e.g. a native picker is open).
  summary?: string;
  target: NavigationEntry;
  linkLabel: string;
}

type Outcome = "completed" | "failed" | "attention";
const labels: Record<Outcome, string> = {
  completed: "Abgeschlossen",
  failed: "Nicht abgeschlossen",
  attention: "Handlung nötig",
};
const listeners = new Set<() => void>();
let activities: readonly BackgroundTaskView[] = [];
let libraryId = getVerifiedWorkspaceLibraryId();
let generation = 0;
let sequence = 0;

function publish(next: readonly BackgroundTaskView[]) {
  activities = next;
  for (const listener of listeners) listener();
}

subscribeToVerifiedLibraryIdentity((verified) => {
  if (verified === libraryId) return;
  libraryId = verified;
  generation += 1;
  publish([]);
});

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useOperationActivities() {
  return useSyncExternalStore(
    subscribe,
    () => activities,
    () => activities,
  );
}

/** Report only work the caller can observe. Keep terminal receipts in this session, not across library switches. */
export function beginOperationActivity({ title, summary, target, linkLabel }: OperationOptions) {
  const startedIn = generation;
  const id = `operation:${++sequence}`;
  let settled = false;
  function show(message: string, outcome?: Outcome) {
    if (settled || startedIn !== generation) return;
    settled = Boolean(outcome);
    const row: BackgroundTaskView = {
      id,
      sourceId: id,
      kind: "library",
      controlState: outcome ? "terminal" : "running",
      title,
      status: outcome ? labels[outcome] : "In Arbeit",
      summary: message,
      tone: outcome ?? "active",
      progress: null,
      etaSeconds: null,
      elapsedSeconds: null,
      finishedAt: outcome ? new Date().toISOString() : null,
      details: { href: navigationHash(target), label: linkLabel },
    };
    const previousPosition = activities.findIndex((entry) => entry.id === id);
    const next =
      previousPosition === -1
        ? [row, ...activities]
        : activities.map((entry) => (entry.id === id ? row : entry));
    const recentReceipts = next
      .filter((entry) => entry.controlState === "terminal")
      .sort((a, b) => (b.finishedAt ?? "").localeCompare(a.finishedAt ?? ""))
      .slice(0, 8);
    const kept = new Set(recentReceipts);
    publish(next.filter((entry) => entry.controlState !== "terminal" || kept.has(entry)));
  }
  if (summary) show(summary);
  return {
    id,
    complete: (message: string) => show(message, "completed"),
    fail: (message: string) => show(message, "failed"),
    attention: (message: string) => show(message, "attention"),
    dismiss: () => {
      settled = true;
      if (startedIn === generation && activities.some((entry) => entry.id === id)) {
        publish(activities.filter((entry) => entry.id !== id));
      }
    },
  };
}
