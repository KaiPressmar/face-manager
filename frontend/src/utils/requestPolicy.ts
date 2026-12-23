/**
 * Pure request policies shared by `api.ts`: retrying writes while the library
 * is briefly busy, and sharing identical reads that are already in flight.
 * Kept free of browser globals so the rules can be unit-tested in Node.
 */

/** Total attempts for a write the server rejected as busy (first try included). */
export const MAX_BUSY_ATTEMPTS = 3;
const MIN_BUSY_DELAY_MS = 500;
const MAX_BUSY_DELAY_MS = 8_000;

/**
 * Writes that are safe to send again after a busy 503. The server raises that
 * answer before it changes anything, and these requests carry their own
 * expectations (tokens, revisions, expected faces), so a repeat that no longer
 * fits is rejected instead of applied twice.
 */
const BUSY_RETRY_PATHS = [
  /^\/api\/faces\/batch$/,
  /^\/api\/faces\/action-history\/(undo|redo)$/,
  /^\/api\/person-suggestions\/(accept|\d+\/dismiss)$/,
  /^\/api\/review-suggestions\/(accept|\d+\/dismiss)$/,
  /^\/api\/person-batch-suggestions\/(accept|dismiss)$/,
  /^\/api\/assignment-review\/[a-z-]+$/,
  /^\/api\/clusters\/\d+(\/[a-z-]+)?$/,
  /^\/api\/persons(\/\d+)?(\/[a-z-]+)?$/,
];

/** Request bodies that can be sent again unchanged. Streams cannot. */
function isReplayableBody(body: unknown) {
  return (
    body === undefined ||
    body === null ||
    typeof body === "string" ||
    (typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams) ||
    (typeof FormData !== "undefined" && body instanceof FormData) ||
    (typeof Blob !== "undefined" && body instanceof Blob)
  );
}

export function isBusyRetryable(method: string, path: string, body?: unknown) {
  const verb = method.toUpperCase();
  if (verb === "GET" || verb === "HEAD" || verb === "OPTIONS") return false;
  return isReplayableBody(body) && BUSY_RETRY_PATHS.some((pattern) => pattern.test(path));
}

/** `Retry-After` in milliseconds (seconds or an HTTP date); null when absent or unusable. */
export function parseRetryAfter(value: string | null | undefined, now: number): number | null {
  const text = value?.trim();
  if (!text) return null;
  if (/^\d+(\.\d+)?$/.test(text)) return Math.round(Number(text) * 1000);
  const date = Date.parse(text);
  return Number.isFinite(date) ? Math.max(0, date - now) : null;
}

/**
 * Wait before retry number `attempt` (1 = first retry): never shorter than the
 * server asked for, doubling per attempt, capped so the user is not left waiting.
 */
export function busyRetryDelay(attempt: number, retryAfterMs: number | null) {
  const backoff = MIN_BUSY_DELAY_MS * 2 ** Math.max(0, attempt - 1);
  return Math.min(MAX_BUSY_DELAY_MS, Math.max(retryAfterMs ?? 0, backoff));
}

function abortError() {
  return typeof DOMException !== "undefined"
    ? new DOMException("The operation was aborted.", "AbortError")
    : Object.assign(new Error("The operation was aborted."), { name: "AbortError" });
}

export function waitFor(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", stop);
      resolve();
    }, ms);
    const stop = () => {
      clearTimeout(timer);
      reject(abortError());
    };
    signal?.addEventListener("abort", stop, { once: true });
  });
}

interface SharedEntry {
  promise: Promise<unknown>;
  controller: AbortController;
  generation: number;
  consumers: number;
}

/**
 * Lets callers that ask for the same read at the same time share one request.
 * A request only serves callers of the same data generation: after a write or a
 * change event (`invalidate`), new callers start a fresh request instead of
 * joining one that may already be outdated. Each caller keeps its own abort
 * signal; the shared request stops only when every caller has left.
 */
export function createSharedRequests() {
  const entries = new Map<string, SharedEntry>();
  let generation = 0;

  function invalidate() {
    generation += 1;
  }

  function run<T>(
    key: string,
    signal: AbortSignal | undefined,
    start: (signal: AbortSignal) => Promise<T>,
  ): Promise<T> {
    if (signal?.aborted) return Promise.reject(abortError());
    let entry = entries.get(key);
    if (!entry || entry.generation !== generation) {
      const controller = new AbortController();
      const created: SharedEntry = {
        controller,
        generation,
        consumers: 0,
        promise: Promise.resolve(),
      };
      created.promise = start(controller.signal).finally(() => {
        if (entries.get(key) === created) entries.delete(key);
      });
      // Every consumer handles the outcome; this keeps an abandoned request quiet.
      created.promise.catch(() => undefined);
      entries.set(key, created);
      entry = created;
    }
    const shared = entry;
    shared.consumers += 1;
    return new Promise<T>((resolve, reject) => {
      let settled = false;
      const leave = () => {
        if (settled) return;
        settled = true;
        signal?.removeEventListener("abort", onAbort);
        shared.consumers -= 1;
      };
      const onAbort = () => {
        leave();
        if (shared.consumers <= 0) {
          shared.controller.abort();
          if (entries.get(key) === shared) entries.delete(key);
        }
        reject(abortError());
      };
      signal?.addEventListener("abort", onAbort, { once: true });
      shared.promise.then(
        (value) => {
          if (!settled) {
            leave();
            resolve(value as T);
          }
        },
        (error) => {
          if (!settled) {
            leave();
            reject(error);
          }
        },
      );
    });
  }

  return { run, invalidate, size: () => entries.size };
}
