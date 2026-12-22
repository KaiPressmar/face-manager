import {
  eventsUrl,
  invalidateLibraryMediaUrls,
  invalidateSharedReads,
  resetMediaToken,
  type PhotoSourceAvailability,
} from "./api";

/**
 * Live backend event channel over Server-Sent Events.
 *
 * A single shared `EventSource` is opened lazily on the first subscription and
 * closed when the last subscriber leaves. This replaces the per-component
 * polling loops: the server pushes the latest snapshot for every topic on
 * connect and again whenever state changes, and `EventSource` reconnects
 * automatically if the connection drops.
 */

export type EventTopic =
  | "imports"
  | "autocluster"
  | "thumbnail-warmup"
  | "background-activities"
  | "photo-sources"
  | "photo-source-recovered"
  | "image-path-cleanup"
  | "update-download"
  | "person-suggestions"
  | "assignment-review"
  | "favorites"
  | "clusters";

export type ConnectionStatus = "connecting" | "open" | "closed";

/** Payload of the `clusters` topic: what changed and in which library. */
export interface ClustersEvent {
  reason?: string;
  library_id?: string;
  source?: string;
  revision?: number;
  /** Content revision of the person list; clients reload persons only when it differs. */
  persons_revision?: string;
}

/** Topics whose events mean that cached reads of review data are outdated. */
const DATA_TOPICS = new Set<EventTopic>(["clusters", "person-suggestions", "assignment-review"]);

type TopicHandler = (data: unknown) => void;
type StatusHandler = (status: ConnectionStatus) => void;

const topicHandlers = new Map<EventTopic, Set<TopicHandler>>();
const statusHandlers = new Set<StatusHandler>();
const libraryHintHandlers = new Set<(id: string) => void>();
const verifiedLibraryHandlers = new Set<(id: string) => void>();

let source: EventSource | null = null;
let status: ConnectionStatus = "closed";
let currentLibraryId: string | undefined;
let verifiedLibraryId: string | undefined;

const ALL_TOPICS: EventTopic[] = [
  "imports",
  "autocluster",
  "thumbnail-warmup",
  "background-activities",
  "photo-sources",
  "photo-source-recovered",
  "image-path-cleanup",
  "update-download",
  "person-suggestions",
  "assignment-review",
  "favorites",
  "clusters",
];

function setStatus(next: ConnectionStatus) {
  if (status === next) return;
  status = next;
  for (const handler of statusHandlers) {
    handler(next);
  }
}

const sourceRecoveryHandlers = new Set<() => void>();
const recoveredSourceEpochs = new Map<string, number>();
let unavailableSourceScopes = new Set<string>();
let sourceRecoveryEpoch = 0;
let mediaSourceIds = new Map<string, string>();

function sourcePath(path: string): string {
  const clean = path
    .replace(/\\/g, "/")
    .replace(/^\/\/\?\/UNC\//i, "//")
    .replace(/^\/\/\?\//, "");
  const windows = /^[a-z]:|^\/\//i.test(clean);
  const normalized = clean.replace(/\/+$/, "") || "/";
  return windows ? normalized.toLowerCase() : normalized;
}

function sourceContains(root: string, path: string): boolean {
  const within = (base: string, value: string) =>
    value === base || value.startsWith(base.endsWith("/") ? base : base + "/");
  if (within(root, path)) return true;

  // A Windows client of a WSL server displays drive paths for registered /mnt paths.
  const asDrive = (value: string) => value.replace(/^\/mnt\/([a-z])(?=\/|$)/i, "$1:").toLowerCase();
  if (/^[a-z]:/i.test(root) && /^\/mnt\/[a-z](?:\/|$)/i.test(path))
    return within(root, asDrive(path));
  if (/^[a-z]:/i.test(path) && /^\/mnt\/[a-z](?:\/|$)/i.test(root))
    return within(asDrive(root), path);
  return false;
}

export function updatePhotoSourceScopes({ unavailable }: PhotoSourceAvailability) {
  const next = new Set<string>();
  for (const source of unavailable) {
    const mount = sourcePath(source.path);
    for (const folder of source.folders.length ? source.folders : [source.path]) {
      const root = sourcePath(folder);
      // A missing nested mount only blocks its own photos within the registered folder.
      next.add(sourceContains(root, mount) ? mount : root);
    }
  }
  const recovered = [...unavailableSourceScopes].filter((scope) => !next.has(scope));
  unavailableSourceScopes = next;
  recordSourceRecovery(recovered);
}

function recordSourceRecovery(recovered: string[]) {
  if (!recovered.length) return;
  sourceRecoveryEpoch += 1;
  for (const scope of recovered) {
    recoveredSourceEpochs.delete(scope);
    recoveredSourceEpochs.set(scope, sourceRecoveryEpoch);
  }
  while (recoveredSourceEpochs.size > 128) {
    const oldest = recoveredSourceEpochs.keys().next();
    if (oldest.done) break;
    recoveredSourceEpochs.delete(oldest.value);
  }
  for (const callback of sourceRecoveryHandlers) callback();
}

export function photoMediaRequestEpoch(): number {
  return sourceRecoveryEpoch;
}

export function subscribeToPhotoSourceRecovery(
  paths: string[],
  since: number,
  retry: () => void,
): () => void {
  const locations = paths.filter(Boolean).map(sourcePath);
  const check = () => {
    const shouldRetry = [...recoveredSourceEpochs].some(
      ([root, epoch]) =>
        epoch > since &&
        locations.some(
          (path) =>
            sourceContains(root, path) &&
            ![...unavailableSourceScopes].some((blocked) => sourceContains(blocked, path)),
        ),
    );
    if (shouldRetry) {
      sourceRecoveryHandlers.delete(check);
      retry();
    }
  };
  sourceRecoveryHandlers.add(check);
  ensureConnection();
  check();
  return () => {
    sourceRecoveryHandlers.delete(check);
    closeConnectionIfIdle();
  };
}

function notifyTopic(topic: EventTopic, payload: unknown) {
  // Reads started before this change must not be shared with the reloads it triggers.
  if (DATA_TOPICS.has(topic) && (payload as ClustersEvent | null)?.reason !== "library_identity")
    invalidateSharedReads();
  if (
    topic === "clusters" &&
    (payload as { reason?: string } | null)?.reason === "database_import"
  ) {
    invalidateLibraryMediaUrls();
    // Crops of the previous library must not be served from the browser cache.
    resetMediaToken();
    unavailableSourceScopes.clear();
    recoveredSourceEpochs.clear();
    mediaSourceIds.clear();
  }
  if (
    topic === "photo-sources" &&
    Array.isArray((payload as PhotoSourceAvailability | null)?.unavailable)
  ) {
    updatePhotoSourceScopes(payload as PhotoSourceAvailability);
  }
  if (topic === "photo-source-recovered") {
    const recovery = payload as { roots?: Record<string, string>; library_id?: string } | null;
    if (recovery?.library_id && recovery.library_id === currentLibraryId && recovery.roots) {
      const current = new Map(Object.entries(recovery.roots));
      const recovered = [...current].filter(
        ([path, id]) => path && id !== mediaSourceIds.get(path),
      );
      mediaSourceIds = current;
      recordSourceRecovery(recovered.map(([path]) => sourcePath(path)));
    }
  }
  for (const handler of topicHandlers.get(topic) ?? []) {
    handler(payload);
  }
}

function dispatch(topic: EventTopic, event: MessageEvent) {
  let parsed: unknown;
  try {
    parsed = JSON.parse(event.data);
  } catch {
    return;
  }
  const update = parsed as { library_id?: unknown; reason?: string } | null;
  if (topic === "clusters" && typeof update?.library_id === "string" && update.library_id) {
    if (update.library_id !== verifiedLibraryId) {
      // A retained or queued event may describe a previously unseen old library.
      for (const hint of libraryHintHandlers) hint(update.library_id);
      return;
    }
    if (update.reason === "database_import") return; // Already announced by authoritative verification.
  }
  notifyTopic(topic, parsed);
}

export function seedWorkspaceLibraryId(id?: string) {
  currentLibraryId ??= id;
}

export function publishWorkspaceLibraryId(id: string) {
  const changed = Boolean(currentLibraryId && currentLibraryId !== id);
  currentLibraryId = verifiedLibraryId = id;
  notifyTopic("clusters", {
    library_id: id,
    reason: changed ? "database_import" : "library_identity",
  });
  for (const handler of verifiedLibraryHandlers) handler(id);
}

export function subscribeToLibraryIdentityHints(handler: (id: string) => void) {
  libraryHintHandlers.add(handler);
  return () => {
    libraryHintHandlers.delete(handler);
  };
}

export function subscribeToVerifiedLibraryIdentity(handler: (id: string) => void) {
  verifiedLibraryHandlers.add(handler);
  return () => {
    verifiedLibraryHandlers.delete(handler);
  };
}

export function getVerifiedWorkspaceLibraryId() {
  return verifiedLibraryId;
}

function ensureConnection() {
  if (source) return;
  setStatus("connecting");
  const connection = new EventSource(eventsUrl());
  source = connection;
  connection.onopen = () => {
    if (source === connection) setStatus("open");
  };
  connection.onerror = () => {
    if (source !== connection) return;
    // EventSource retries on its own; surface the interim disconnected state.
    setStatus(connection.readyState === EventSource.CONNECTING ? "connecting" : "closed");
  };
  for (const topic of ALL_TOPICS) {
    connection.addEventListener(topic, (event) => {
      if (source === connection) dispatch(topic, event as MessageEvent);
    });
  }
}

function closeConnectionIfIdle() {
  const hasSubscribers = ALL_TOPICS.some((topic) => (topicHandlers.get(topic)?.size ?? 0) > 0);
  if (hasSubscribers || sourceRecoveryHandlers.size || !source) return;
  source.close();
  source = null;
  setStatus("closed");
}

/**
 * Subscribe to live updates for one topic.
 *
 * @param topic - Channel to listen on.
 * @param handler - Called with the parsed payload on connect and each update.
 * @returns Unsubscribe function; closes the shared connection when the last
 *   subscriber across all topics leaves.
 */
export function subscribeToTopic<T = unknown>(
  topic: EventTopic,
  handler: (data: T) => void,
): () => void {
  let handlers = topicHandlers.get(topic);
  if (!handlers) {
    handlers = new Set();
    topicHandlers.set(topic, handlers);
  }
  const wrapped: TopicHandler = (data) => handler(data as T);
  handlers.add(wrapped);
  ensureConnection();

  return () => {
    const set = topicHandlers.get(topic);
    set?.delete(wrapped);
    closeConnectionIfIdle();
  };
}

/** Current state of the shared event stream; polling is only needed while it is not open. */
export function getConnectionStatus(): ConnectionStatus {
  return status;
}

/**
 * Observe the shared connection status, e.g. to show an "offline" hint.
 *
 * @param handler - Called immediately with the current status and on changes.
 * @returns Unsubscribe function.
 */
export function subscribeToConnectionStatus(handler: StatusHandler): () => void {
  statusHandlers.add(handler);
  handler(status);
  return () => {
    statusHandlers.delete(handler);
  };
}
