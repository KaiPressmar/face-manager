import type { ImportIssue } from "../../utils/api";

export type TaskTone = "active" | "waiting" | "completed" | "attention" | "failed" | "cancelled";
type TaskKind = "import" | "groups" | "previews" | "library";
type TaskControlState =
  "queued" | "waiting_for_source" | "running" | "paused" | "cancelling" | "restarting" | "terminal";

export type BackgroundTaskView = {
  id: string;
  sourceId: string;
  kind: TaskKind;
  controlState: TaskControlState;
  title: string;
  status: string;
  summary: string;
  animateUnknownProgress?: boolean;
  unsupportedFormatSummary?: string;
  earlierResult?: string;
  error?: string | null;
  retryFolder?: string;
  retryScope?: "issues" | "folder";
  issues?: ImportIssue[];
  issueCount?: number;
  tone: TaskTone;
  progress: number | null;
  progressDetail?: string;
  etaSeconds: number | null;
  elapsedSeconds: number | null;
  finishedAt: string | null;
  details?: { href: string; label: string };
  blockingImportActivityId?: string;
  importResults?: { photos: number; faces: number; ready: boolean; pendingFaceAnalysis: number };
  waitingForFaceAnalysis?: boolean;
};
