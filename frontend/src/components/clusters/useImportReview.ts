import { useCallback, useEffect, useRef, useState } from "react";

import { API_BASE, apiFetch, fetchImportQueue, readApiError, type ImportJob } from "../../utils/api";
import { subscribeToConnectionStatus, subscribeToTopic } from "../../utils/events";

interface ImportReview {
  review_ready: boolean;
  face_ids: number[];
  group_counts: Record<string, number>;
}

export function importReviewLabel(job: ImportJob) {
  const segments = job.folder_path.split(/[\\/]/).filter(Boolean);
  const name = segments[segments.length - 1] || job.folder_path;
  const date = new Date(job.created_at);
  return Number.isNaN(date.getTime()) ? name : `${name} · ${date.toLocaleDateString("de-DE", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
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
    let queueRevision = 0;
    let scopeFromQueue: string | undefined;
    const loadJobs = () => {
      const currentRevision = ++queueRevision;
      void fetchImportQueue().then(({ jobs }) => {
        if (!disposed && queueRevision === currentRevision) setJobs(jobs);
      }).catch(() => undefined);
    };
    const load = () => {
      if (!jobId) return;
      request?.abort();
      const controller = new AbortController();
      request = controller;
      const { signal } = controller;
      void apiFetch(`${API_BASE}/imports/${encodeURIComponent(jobId)}/review`, { signal })
        .then(async (response) => {
          if (!response.ok) throw new Error(await readApiError(response, "Dieser Import konnte nicht geladen werden."));
          return await response.json() as ImportReview;
        })
        .then((data) => { if (!signal.aborted) setResult({ jobId, data }); })
        .catch((error: unknown) => {
          if (!signal.aborted) setResult({ jobId, error: error instanceof Error ? error.message : "Dieser Import konnte nicht geladen werden." });
        });
    };
    const schedule = () => {
      if (!jobId || timer !== undefined) return;
      timer = window.setTimeout(() => {
        timer = undefined;
        load();
      }, 350);
    };
    loadScope.current = load;
    loadJobs();
    load();
    const unsubscribeImports = subscribeToTopic<{ jobs: ImportJob[] }>("imports", (snapshot) => {
      queueRevision += 1;
      if (!Array.isArray(snapshot?.jobs)) return;
      setJobs(snapshot.jobs);
      const job = snapshot.jobs.find(({ id }) => id === jobId);
      const scope = job ? `${job.review_ready}:${job.review_face_count}` : "";
      if (scope !== scopeFromQueue) {
        scopeFromQueue = scope;
        schedule();
      }
    });
    const unsubscribeClusters = subscribeToTopic<{ reason?: string }>("clusters", (event) => {
      if (event?.reason === "database_import") {
        queueRevision += 1;
        scopeFromQueue = undefined;
        request?.abort();
        window.clearTimeout(timer);
        timer = undefined;
        setJobs([]);
        setResult(undefined);
      } else {
        schedule();
      }
    });
    let observeReconnect = false;
    const unsubscribeConnection = subscribeToConnectionStatus((status) => {
      if (observeReconnect && status === "open") {
        loadJobs();
        schedule();
      }
      observeReconnect = status !== "open";
    });
    return () => {
      disposed = true;
      request?.abort();
      window.clearTimeout(timer);
      loadScope.current = () => {};
      unsubscribeImports();
      unsubscribeClusters();
      unsubscribeConnection();
    };
  }, [active, jobId]);

  return { jobs: jobs.filter((job) => (job.photos_available ?? 0) > 0 || job.id === jobId),
    review: jobId && result?.jobId === jobId ? result.data : undefined,
    error: jobId && result?.jobId === jobId ? result.error : undefined, refresh };
}
