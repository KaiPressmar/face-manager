import { useCallback, useEffect, useRef, useState } from "react";

import {
  API_BASE,
  apiFetch,
  fetchImportQueue,
  readApiError,
  type AutoClusterTaskState,
  type ImportJob,
} from "../../utils/api";
import { subscribeToConnectionStatus, subscribeToTopic } from "../../utils/events";

type ReclusterStatus = NonNullable<AutoClusterTaskState["task"]>["status"];
const reclusterStopped = (status?: ReclusterStatus) =>
  status === "paused" || status === "completed" || status === "cancelled" || status === "failed";

interface ImportReview {
  review_ready: boolean;
  face_ids: number[];
  group_counts: Record<string, number>;
}

export function importReviewLabel(job: ImportJob) {
  const segments = job.folder_path.split(/[\\/]/).filter(Boolean);
  const name = segments[segments.length - 1] || job.folder_path;
  const date = new Date(job.created_at);
  return Number.isNaN(date.getTime())
    ? name
    : `${name} · ${date.toLocaleDateString("de-DE", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      })}`;
}

export function useImportReview(active: boolean, jobId?: string) {
  const [jobs, setJobs] = useState<ImportJob[]>([]);
  const [result, setResult] = useState<{ jobId: string; data?: ImportReview; error?: string }>();
  const loadScope = useRef<() => void>(() => {});
  const refresh = useCallback(() => loadScope.current(), []);
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    let request: AbortController | undefined;
    let timer: number | undefined;
    let scopeNeedsFollowup = false;
    let reclusterChangedScope = false;
    let reclusterStatus: ReclusterStatus | undefined;
    let queueRevision = 0;
    let scopeFromQueue: string | undefined;
    const loadJobs = () => {
      const currentRevision = ++queueRevision;
      void fetchImportQueue()
        .then(({ jobs }) => {
          if (!disposed && queueRevision === currentRevision) setJobs(jobs);
        })
        .catch(() => undefined);
    };
    const load = () => {
      if (!jobId || disposed) return;
      window.clearTimeout(timer);
      timer = undefined;
      if (request) {
        scopeNeedsFollowup = true;
        return;
      }
      const controller = new AbortController();
      request = controller;
      const { signal } = controller;
      void apiFetch(`${API_BASE}/imports/${encodeURIComponent(jobId)}/review`, { signal })
        .then(async (response) => {
          if (!response.ok)
            throw new Error(
              await readApiError(response, "Dieser Import konnte nicht geladen werden."),
            );
          return (await response.json()) as ImportReview;
        })
        .then((data) => {
          if (!signal.aborted) setResult({ jobId, data });
        })
        .catch((error: unknown) => {
          if (!signal.aborted)
            setResult({
              jobId,
              error:
                error instanceof Error
                  ? error.message
                  : "Dieser Import konnte nicht geladen werden.",
            });
        })
        .finally(() => {
          if (request !== controller) return;
          request = undefined;
          if (scopeNeedsFollowup) {
            scopeNeedsFollowup = false;
            load();
          }
        });
    };
    const schedule = (urgent = false) => {
      if (!jobId || disposed) return;
      if (request) {
        scopeNeedsFollowup = true;
        return;
      }
      if (!urgent && timer !== undefined) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(load, urgent ? 0 : 350);
    };
    loadScope.current = load;
    loadJobs();
    load();
    const unsubscribeImports = subscribeToTopic<{ jobs: ImportJob[] }>("imports", (snapshot) => {
      queueRevision += 1;
      if (!Array.isArray(snapshot?.jobs)) return;
      setJobs(snapshot.jobs);
      const job = snapshot.jobs.find(({ id }) => id === jobId);
      const stopped =
        job?.status === "completed" || job?.status === "failed" || job?.status === "cancelled";
      const scope = job ? `${job.review_ready}:${job.review_face_count}:${stopped}` : "";
      if (scope !== scopeFromQueue) {
        scopeFromQueue = scope;
        schedule(stopped || job?.review_ready === true);
      }
    });
    const unsubscribeClusters = subscribeToTopic<{
      reason?: string;
      source?: "import" | "recluster";
    }>("clusters", (event) => {
      if (event?.reason === "database_import") {
        queueRevision += 1;
        scopeFromQueue = undefined;
        request?.abort();
        request = undefined;
        window.clearTimeout(timer);
        timer = undefined;
        scopeNeedsFollowup = false;
        reclusterChangedScope = false;
        reclusterStatus = undefined;
        setJobs([]);
        setResult(undefined);
      } else if (event?.reason === "background_progress" && event.source === "recluster") {
        if (reclusterStopped(reclusterStatus)) schedule(true);
        else reclusterChangedScope = true;
      } else if (
        event?.reason !== "library_identity" &&
        !(event?.reason === "background_progress" && event.source === "import")
      ) {
        if (event?.reason === "autocluster") reclusterChangedScope = false;
        schedule(event?.reason === "import_completed" || event?.reason === "autocluster");
      }
    });
    const unsubscribeTasks = subscribeToTopic<AutoClusterTaskState>("autocluster", ({ task }) => {
      reclusterStatus = task?.status;
      if (!reclusterChangedScope || !reclusterStopped(reclusterStatus)) return;
      reclusterChangedScope = false;
      schedule(true);
    });
    let wasOpen = false;
    let observeReconnect = false;
    const unsubscribeConnection = subscribeToConnectionStatus((status) => {
      if (status === "open") {
        if (observeReconnect) {
          loadJobs();
          schedule(true);
        }
        wasOpen = true;
        observeReconnect = false;
      } else if (wasOpen) observeReconnect = true;
    });
    return () => {
      disposed = true;
      request?.abort();
      window.clearTimeout(timer);
      loadScope.current = () => {};
      unsubscribeImports();
      unsubscribeClusters();
      unsubscribeTasks();
      unsubscribeConnection();
    };
  }, [active, jobId]);

  return {
    jobs: jobs.filter((job) => (job.photos_available ?? 0) > 0 || job.id === jobId),
    review: jobId && result?.jobId === jobId ? result.data : undefined,
    error: jobId && result?.jobId === jobId ? result.error : undefined,
    refresh,
  };
}
