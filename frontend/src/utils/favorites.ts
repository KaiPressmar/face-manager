import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import { setFavorites, setImageFavorite } from "./api";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToTopic,
  subscribeToVerifiedLibraryIdentity,
} from "./events";

/**
 * Shared favorite state for every photo view.
 *
 * Lists and galleries keep the `is_favorite` value they loaded. Local changes
 * and live `favorites` events are kept here as overrides, so every heart for
 * the same photo shows the same state without each host patching its data.
 */

export interface FavoriteChange {
  /** Changed photos, or null when changes may have been missed. */
  imageIds: number[] | null;
  favorite?: boolean;
  origin: "local" | "remote";
}

interface FavoriteEvent {
  library_id?: string;
  revision?: number;
  image_ids?: number[] | null;
  favorite?: boolean;
}

interface PendingFavorite {
  /** Override before the first unconfirmed local change. */
  base: boolean | undefined;
  desired: boolean;
  inflight: boolean;
}

const overrides = new Map<number, boolean>();
const pending = new Map<number, PendingFavorite>();
/** Photos with a running multi-photo request, counted per request. */
const bulkPending = new Map<number, number>();
/** Newest remote change that arrived while a local request was running. */
const deferredRemote = new Map<number, { favorite: boolean; revision: number | undefined }>();
/** Revision of the latest local write per photo; older remote events are ignored. */
const localRevisions = new Map<number, number>();
const failed = new Map<number, { message: string; source?: string; timer: number }>();
const ERROR_DISPLAY_MS = 8000;
const storeListeners = new Set<() => void>();
const changeListeners = new Set<(change: FavoriteChange) => void>();
let version = 0;
let lastRevision: number | undefined;
let libraryId: string | undefined;
/** Changes on every library switch so late answers from the old library are dropped. */
let storeEpoch = 0;
let eventSubscription: (() => void) | undefined;
let identitySubscription: (() => void) | undefined;

function emitStore() {
  version += 1;
  for (const listener of storeListeners) listener();
}

function emitChange(change: FavoriteChange) {
  for (const listener of changeListeners) listener(change);
}

function resetStore() {
  storeEpoch += 1;
  overrides.clear();
  pending.clear();
  bulkPending.clear();
  deferredRemote.clear();
  localRevisions.clear();
  for (const { timer } of failed.values()) window.clearTimeout(timer);
  failed.clear();
  lastRevision = undefined;
  emitStore();
}

function isBusy(imageId: number) {
  return pending.has(imageId) || bulkPending.has(imageId);
}

function setFailure(imageId: number, message: string, source?: string) {
  const previous = failed.get(imageId);
  if (previous) window.clearTimeout(previous.timer);
  const timer = window.setTimeout(() => {
    if (failed.get(imageId)?.timer !== timer) return;
    failed.delete(imageId);
    emitStore();
  }, ERROR_DISPLAY_MS);
  failed.set(imageId, { message, source, timer });
}

function clearFailure(imageId: number) {
  const previous = failed.get(imageId);
  if (!previous) return;
  window.clearTimeout(previous.timer);
  failed.delete(imageId);
}

/** Apply a remote change that waited for a local request, if it is newer. */
function settleDeferred(imageId: number) {
  const remote = deferredRemote.get(imageId);
  if (!remote || isBusy(imageId)) return;
  deferredRemote.delete(imageId);
  if (remote.revision !== undefined && (localRevisions.get(imageId) ?? -1) >= remote.revision)
    return;
  overrides.set(imageId, remote.favorite);
}

function recordRevision(ids: number[], revision: unknown) {
  if (typeof revision !== "number") return;
  for (const id of ids) localRevisions.set(id, Math.max(localRevisions.get(id) ?? 0, revision));
}

function handleEvent(event: FavoriteEvent | null) {
  if (!event || typeof event !== "object") return;
  // A replayed event may describe a previous library until the identity is verified.
  const verified = getVerifiedWorkspaceLibraryId();
  if (!event.library_id || !verified || event.library_id !== verified) return;
  const revision = typeof event.revision === "number" ? event.revision : undefined;
  const missed =
    revision !== undefined && lastRevision !== undefined && revision > lastRevision + 1;
  if (revision !== undefined && lastRevision !== undefined && revision <= lastRevision) return;
  if (revision !== undefined) lastRevision = revision;
  if (missed || !Array.isArray(event.image_ids) || typeof event.favorite !== "boolean") {
    // Changes were missed: loaded data from the following reload is more
    // reliable than older overrides, except for requests still running.
    for (const id of [...overrides.keys()]) {
      if (!isBusy(id)) overrides.delete(id);
    }
    localRevisions.clear();
    if (Array.isArray(event.image_ids) && typeof event.favorite === "boolean")
      applyRemote(event.image_ids, event.favorite, revision);
    emitStore();
    emitChange({ imageIds: null, origin: "remote" });
    return;
  }
  const changed = applyRemote(event.image_ids, event.favorite, revision);
  if (changed.length) emitChange({ imageIds: changed, favorite: event.favorite, origin: "remote" });
}

function applyRemote(ids: number[], favorite: boolean, revision: number | undefined) {
  const changed: number[] = [];
  for (const id of ids) {
    if (typeof id !== "number") continue;
    if (revision !== undefined && (localRevisions.get(id) ?? -1) >= revision) continue;
    if (isBusy(id)) {
      deferredRemote.set(id, { favorite, revision });
      continue;
    }
    overrides.set(id, favorite);
    clearFailure(id);
    changed.push(id);
  }
  if (changed.length) emitStore();
  return changed;
}

function ensureSubscriptions() {
  if (!eventSubscription)
    eventSubscription = subscribeToTopic<FavoriteEvent>("favorites", handleEvent);
  if (!identitySubscription) {
    identitySubscription = subscribeToVerifiedLibraryIdentity((id) => {
      if (libraryId && libraryId !== id) resetStore();
      libraryId = id;
    });
  }
}

function releaseSubscriptionsIfIdle() {
  if (storeListeners.size || changeListeners.size) return;
  eventSubscription?.();
  identitySubscription?.();
  eventSubscription = identitySubscription = undefined;
}

function subscribeStore(listener: () => void) {
  storeListeners.add(listener);
  ensureSubscriptions();
  return () => {
    storeListeners.delete(listener);
    releaseSubscriptionsIfIdle();
  };
}

/** Current favorite state of a photo, given the value its view loaded. */
export function isFavorite(imageId: number, loaded?: boolean): boolean {
  return overrides.get(imageId) ?? Boolean(loaded);
}

export function isFavoritePending(imageId: number): boolean {
  return (pending.get(imageId)?.inflight ?? false) || bulkPending.has(imageId);
}

/** Error of the last failed change; with a source, only for the control that made it. */
export function favoriteError(imageId: number, source?: string): string | undefined {
  const failure = failed.get(imageId);
  if (!failure || (failure.source && source && failure.source !== source)) return undefined;
  return failure.message;
}

async function sendFavorite(imageId: number, source?: string) {
  const state = pending.get(imageId);
  if (!state || state.inflight) return;
  const epoch = storeEpoch;
  state.inflight = true;
  emitStore();
  try {
    for (;;) {
      const target = state.desired;
      const result = await setImageFavorite(imageId, target);
      if (epoch !== storeEpoch) return;
      recordRevision([imageId], result?.revision);
      if (state.desired === target) break;
    }
    pending.delete(imageId);
    settleDeferred(imageId);
    emitStore();
    emitChange({ imageIds: [imageId], favorite: overrides.get(imageId), origin: "local" });
  } catch (error) {
    if (epoch !== storeEpoch) return;
    pending.delete(imageId);
    if (state.base === undefined) overrides.delete(imageId);
    else overrides.set(imageId, state.base);
    settleDeferred(imageId);
    setFailure(
      imageId,
      error instanceof Error ? error.message : "Der Favorit konnte nicht gespeichert werden.",
      source,
    );
    emitStore();
  }
}

/**
 * Set one photo's favorite state immediately and save it in the background.
 * Repeated calls while a request runs keep only the latest wanted state.
 */
export function setFavorite(imageId: number, favorite: boolean, source?: string) {
  ensureSubscriptions();
  const state = pending.get(imageId);
  if (state) state.desired = favorite;
  else pending.set(imageId, { base: overrides.get(imageId), desired: favorite, inflight: false });
  overrides.set(imageId, favorite);
  clearFailure(imageId);
  emitStore();
  void sendFavorite(imageId, source);
}

export function toggleFavorite(imageId: number, loaded?: boolean) {
  setFavorite(imageId, !isFavorite(imageId, loaded));
}

/**
 * Mark or unmark several photos. The change shows at once and is undone when
 * saving fails; the error is rethrown for the caller's notice.
 */
export async function updateFavorites(
  imageIds: number[],
  favorite: boolean,
  libraryId?: string,
): Promise<number[]> {
  ensureSubscriptions();
  const unique = [...new Set(imageIds)];
  // A photo whose heart is being saved follows the newest wish through that request.
  for (const id of unique) {
    if (pending.has(id)) setFavorite(id, favorite);
  }
  const ids = unique.filter((id) => !pending.has(id));
  if (!ids.length) return [];
  const epoch = storeEpoch;
  const previous = new Map(ids.map((id) => [id, overrides.get(id)] as const));
  for (const id of ids) {
    overrides.set(id, favorite);
    bulkPending.set(id, (bulkPending.get(id) ?? 0) + 1);
    clearFailure(id);
  }
  emitStore();
  const release = () => {
    for (const id of ids) {
      const count = (bulkPending.get(id) ?? 1) - 1;
      if (count > 0) bulkPending.set(id, count);
      else bulkPending.delete(id);
    }
  };
  try {
    const result = await setFavorites(ids, favorite, libraryId);
    if (epoch !== storeEpoch) return [];
    const acknowledged = new Set(result.image_ids);
    recordRevision(result.image_ids, result.revision);
    release();
    for (const [id, value] of previous) {
      if (!acknowledged.has(id) && !isBusy(id)) {
        if (value === undefined) overrides.delete(id);
        else overrides.set(id, value);
      }
      settleDeferred(id);
    }
    emitStore();
    if (result.image_ids.length)
      emitChange({ imageIds: result.image_ids, favorite, origin: "local" });
    return result.image_ids;
  } catch (error) {
    if (epoch !== storeEpoch) throw error;
    release();
    for (const [id, value] of previous) {
      // A heart clicked meanwhile keeps the newer choice.
      if (pending.has(id) || bulkPending.has(id)) continue;
      if (value === undefined) overrides.delete(id);
      else overrides.set(id, value);
      settleDeferred(id);
    }
    emitStore();
    throw error;
  }
}

/** Live favorite state for one photo; re-renders on every change. */
export function useFavorite(imageId: number | undefined, loaded?: boolean, source?: string) {
  useSyncExternalStore(subscribeStore, () => version);
  const id = imageId ?? -1;
  return {
    favorite: imageId === undefined ? Boolean(loaded) : isFavorite(id, loaded),
    pending: imageId !== undefined && isFavoritePending(id),
    error: imageId === undefined ? undefined : favoriteError(id, source),
  };
}

/** Re-render when any favorite changes, e.g. to derive counts for a selection. */
export function useFavoritesVersion() {
  return useSyncExternalStore(subscribeStore, () => version);
}

export function subscribeToFavoriteChanges(listener: (change: FavoriteChange) => void) {
  changeListeners.add(listener);
  ensureSubscriptions();
  return () => {
    changeListeners.delete(listener);
    releaseSubscriptionsIfIdle();
  };
}

/**
 * Reload a favorites-filtered view after a confirmed change, coalescing bursts.
 * Views without an active favorites filter only reload after missed events.
 */
export function useFavoritesRefresh(filtered: boolean, refresh: () => void, delay = 250) {
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const timer = useRef<number>();
  const schedule = useCallback(() => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => refreshRef.current(), delay);
  }, [delay]);
  useEffect(
    () =>
      subscribeToFavoriteChanges((change) => {
        if (filtered || change.imageIds === null) schedule();
      }),
    [filtered, schedule],
  );
  useEffect(() => () => window.clearTimeout(timer.current), []);
}
