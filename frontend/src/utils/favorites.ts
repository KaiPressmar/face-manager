import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import { setFavorites, setImageFavorite } from "./api";
import { getVerifiedWorkspaceLibraryId, subscribeToTopic, subscribeToVerifiedLibraryIdentity } from "./events";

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
/** Revision of the latest local write per photo; older remote events are ignored. */
const localRevisions = new Map<number, number>();
const failed = new Map<number, string>();
const storeListeners = new Set<() => void>();
const changeListeners = new Set<(change: FavoriteChange) => void>();
let version = 0;
let lastRevision: number | undefined;
let libraryId: string | undefined;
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
  overrides.clear();
  pending.clear();
  localRevisions.clear();
  failed.clear();
  lastRevision = undefined;
  emitStore();
}

function recordRevision(ids: number[], revision: unknown) {
  if (typeof revision !== "number") return;
  for (const id of ids) localRevisions.set(id, Math.max(localRevisions.get(id) ?? 0, revision));
}

function handleEvent(event: FavoriteEvent | null) {
  if (!event || typeof event !== "object") return;
  const verified = getVerifiedWorkspaceLibraryId();
  if (!event.library_id || (verified && event.library_id !== verified)) return;
  const revision = typeof event.revision === "number" ? event.revision : undefined;
  const missed = revision !== undefined && lastRevision !== undefined && revision > lastRevision + 1;
  if (revision !== undefined && lastRevision !== undefined && revision <= lastRevision) return;
  if (revision !== undefined) lastRevision = revision;
  if (missed || !Array.isArray(event.image_ids) || typeof event.favorite !== "boolean") {
    if (Array.isArray(event.image_ids) && typeof event.favorite === "boolean") applyRemote(event.image_ids, event.favorite, revision);
    emitChange({ imageIds: null, origin: "remote" });
    return;
  }
  const changed = applyRemote(event.image_ids, event.favorite, revision);
  if (changed.length) emitChange({ imageIds: changed, favorite: event.favorite, origin: "remote" });
}

function applyRemote(ids: number[], favorite: boolean, revision: number | undefined) {
  const changed: number[] = [];
  for (const id of ids) {
    if (typeof id !== "number" || pending.has(id)) continue;
    if (revision !== undefined && (localRevisions.get(id) ?? -1) >= revision) continue;
    overrides.set(id, favorite);
    failed.delete(id);
    changed.push(id);
  }
  if (changed.length) emitStore();
  return changed;
}

function ensureSubscriptions() {
  if (!eventSubscription) eventSubscription = subscribeToTopic<FavoriteEvent>("favorites", handleEvent);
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
  return pending.get(imageId)?.inflight ?? false;
}

export function favoriteError(imageId: number): string | undefined {
  return failed.get(imageId);
}

async function sendFavorite(imageId: number) {
  const state = pending.get(imageId);
  if (!state || state.inflight) return;
  state.inflight = true;
  emitStore();
  try {
    for (;;) {
      const target = state.desired;
      const result = await setImageFavorite(imageId, target);
      recordRevision([imageId], result?.revision);
      if (state.desired === target) break;
    }
    pending.delete(imageId);
    emitStore();
    emitChange({ imageIds: [imageId], favorite: overrides.get(imageId), origin: "local" });
  } catch (error) {
    pending.delete(imageId);
    if (state.base === undefined) overrides.delete(imageId);
    else overrides.set(imageId, state.base);
    failed.set(imageId, error instanceof Error ? error.message : "Der Favorit konnte nicht gespeichert werden.");
    emitStore();
  }
}

/**
 * Set one photo's favorite state immediately and save it in the background.
 * Repeated calls while a request runs keep only the latest wanted state.
 */
export function setFavorite(imageId: number, favorite: boolean) {
  ensureSubscriptions();
  const state = pending.get(imageId);
  if (state) state.desired = favorite;
  else pending.set(imageId, { base: overrides.get(imageId), desired: favorite, inflight: false });
  overrides.set(imageId, favorite);
  failed.delete(imageId);
  emitStore();
  void sendFavorite(imageId);
}

export function toggleFavorite(imageId: number, loaded?: boolean) {
  setFavorite(imageId, !isFavorite(imageId, loaded));
}

/**
 * Mark or unmark several photos. The change shows at once and is undone when
 * saving fails; the error is rethrown for the caller's notice.
 */
export async function updateFavorites(imageIds: number[], favorite: boolean): Promise<number> {
  ensureSubscriptions();
  const ids = [...new Set(imageIds)].filter((id) => !pending.has(id));
  if (!ids.length) return 0;
  const previous = new Map(ids.map((id) => [id, overrides.get(id)] as const));
  for (const id of ids) {
    overrides.set(id, favorite);
    failed.delete(id);
  }
  emitStore();
  try {
    const result = await setFavorites(ids, favorite);
    recordRevision(ids, result.revision);
    emitChange({ imageIds: ids, favorite, origin: "local" });
    return result.changed;
  } catch (error) {
    for (const [id, value] of previous) {
      if (value === undefined) overrides.delete(id);
      else overrides.set(id, value);
    }
    emitStore();
    throw error;
  }
}

/** Live favorite state for one photo; re-renders on every change. */
export function useFavorite(imageId: number | undefined, loaded?: boolean) {
  useSyncExternalStore(subscribeStore, () => version);
  const id = imageId ?? -1;
  return {
    favorite: imageId === undefined ? Boolean(loaded) : isFavorite(id, loaded),
    pending: imageId !== undefined && isFavoritePending(id),
    error: imageId === undefined ? undefined : favoriteError(id),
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
  useEffect(() => subscribeToFavoriteChanges((change) => {
    if (filtered || change.imageIds === null) schedule();
  }), [filtered, schedule]);
  useEffect(() => () => window.clearTimeout(timer.current), []);
}
