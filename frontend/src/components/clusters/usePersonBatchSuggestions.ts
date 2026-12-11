import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  acceptPersonBatchSuggestions, dismissPersonBatchSuggestions, fetchPersonBatchSuggestions,
  type FaceHistoryAction, type PersonBatchEntry, type PersonBatchGroup, PersonSuggestionPhotoConflict,
  StalePersonBatch,
} from "../../utils/api";
import { type ClustersEvent, getConnectionStatus, subscribeToConnectionStatus, subscribeToTopic } from "../../utils/events";
import type { EchoFilter } from "../../utils/refreshCoalescing";
import {
  appendGroups, blockingConflictFaces, excludedBatchFaces, keepExclusions, selectedBatchFaces, toggleFaceExclusion,
  toggleGroupExclusion, withoutFaces,
} from "./personBatchSelection";

export const BATCH_PERSON_PAGE = 10;
export const BATCH_GROUP_PAGE = 40;
/** Fallback refresh while the live event stream is down. */
export const BATCH_POLL_MS = 15_000;
const RELOAD_DELAY_MS = 150;
const EVENT_RELOAD_DELAY_MS = 400;

export interface BatchPerson extends PersonBatchEntry {
  /** Server offset of the next page of groups. */
  nextGroupOffset: number;
  loadingGroups?: boolean;
  groupError?: string;
  conflict?: PersonSuggestionPhotoConflict;
  notice?: string;
}

export interface BatchState {
  loaded: boolean;
  loading: boolean;
  error: string | null;
  pending: boolean;
  reviewable: boolean;
  total: number;
  persons: BatchPerson[];
  activeId: number | null;
  exclusions: Readonly<Record<number, ReadonlySet<number>>>;
  unavailable: ReadonlySet<number>;
}

export interface BatchAccepted {
  personName: string;
  count: number;
  historyAction: FaceHistoryAction | null;
}

interface Options {
  /** Load at all (the page is active and not in a person correction or shared review). */
  enabled: boolean;
  /** The batch is on screen; live events reload it, otherwise they only mark it outdated. */
  visible: boolean;
  personId?: number;
  echo: EchoFilter;
  onAccepted: (result: BatchAccepted) => void;
  onMessage: (kind: "error" | "success", message: string) => void;
}

const EMPTY_SET: ReadonlySet<number> = new Set();

const INITIAL: BatchState = {
  loaded: false, loading: false, error: null, pending: false, reviewable: false, total: 0,
  persons: [], activeId: null, exclusions: {}, unavailable: EMPTY_SET,
};

function toPerson(entry: PersonBatchEntry): BatchPerson {
  return { ...entry, nextGroupOffset: entry.group_offset + entry.groups.length };
}

function loadedFaceCount(groups: readonly PersonBatchGroup[]) {
  return groups.reduce((sum, group) => sum + group.face_ids.length, 0);
}

export function usePersonBatchSuggestions({ enabled, visible, personId, echo, onAccepted, onMessage }: Options) {
  const [state, setState] = useState<BatchState>(INITIAL);
  const stateRef = useRef(state);
  stateRef.current = state;
  const callbacks = useRef({ onAccepted, onMessage });
  callbacks.current = { onAccepted, onMessage };
  const inFlight = useRef(new Set<number>());
  const skipped = useRef<number[]>([]);
  const writes = useRef<Promise<void>>(Promise.resolve());
  const request = useRef<AbortController>();
  const followup = useRef(false);
  const stale = useRef(true);
  const reloadTimer = useRef<number>();
  const visibleRef = useRef(visible);
  visibleRef.current = visible;
  const scope = personId;

  const update = useCallback((change: (current: BatchState) => BatchState) => {
    setState((current) => {
      const next = change(current);
      stateRef.current = next;
      return next;
    });
  }, []);

  /** Merge a fresh first page into the queue without disturbing the person being reviewed. */
  const merge = useCallback((items: PersonBatchEntry[], meta: Pick<BatchState, "pending" | "reviewable" | "total">) => {
    update((current) => {
      const previous = new Map(current.persons.map((person) => [person.person_id, person]));
      const persons: BatchPerson[] = [];
      const exclusions: Record<number, ReadonlySet<number>> = { ...current.exclusions };
      for (const item of items) {
        if (inFlight.current.has(item.person_id)) continue;
        const before = previous.get(item.person_id);
        if (before && before.token === item.token && item.person_id === current.activeId) {
          // Same snapshot: keep the loaded pages and the reviewer's place.
          persons.push({ ...before, face_count: item.face_count, group_count: item.group_count });
          continue;
        }
        const next = toPerson(item);
        if (before && before.token !== item.token && item.person_id === current.activeId) {
          next.notice = "Die Vorschläge für diese Person wurden aktualisiert. Deine Abwahl bleibt erhalten.";
        }
        const excluded = exclusions[item.person_id];
        if (excluded) exclusions[item.person_id] = keepExclusions(excluded, next.groups, next.groups.length >= next.group_count);
        persons.push(next);
      }
      // A person still being reviewed stays even if the first page no longer reaches it.
      const active = current.activeId === null ? undefined : previous.get(current.activeId);
      if (active && !persons.some((person) => person.person_id === active.person_id)
        && !inFlight.current.has(active.person_id) && current.total > persons.length && items.length >= BATCH_PERSON_PAGE) {
        persons.push(active);
      }
      const skippedOrder = new Map(skipped.current.map((id, index) => [id, index]));
      persons.sort((left, right) => (skippedOrder.get(left.person_id) ?? -1) - (skippedOrder.get(right.person_id) ?? -1));
      const activeId = current.activeId !== null && persons.some((person) => person.person_id === current.activeId)
        ? current.activeId : persons[0]?.person_id ?? null;
      return { ...current, ...meta, loaded: true, loading: false, error: null, persons, activeId, exclusions };
    });
  }, [update]);

  const reload = useCallback(async function load(): Promise<void> {
    if (request.current) {
      followup.current = true;
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    stale.current = false;
    update((current) => ({ ...current, loading: true }));
    try {
      const loadedPersons = stateRef.current.persons.length + inFlight.current.size;
      const result = await fetchPersonBatchSuggestions({
        personId: scope, limit: Math.min(50, Math.max(BATCH_PERSON_PAGE, loadedPersons)), groupLimit: BATCH_GROUP_PAGE,
      }, controller.signal);
      if (controller.signal.aborted) return;
      merge(result.reviewable ? result.items : [], {
        pending: result.pending, reviewable: result.reviewable,
        total: Math.max(0, result.total - [...inFlight.current].length),
      });
    } catch (error) {
      if (controller.signal.aborted) return;
      update((current) => ({
        ...current, loading: false,
        error: error instanceof Error ? error.message : "Die Sammelvorschläge konnten nicht geladen werden.",
      }));
    } finally {
      if (request.current === controller) {
        request.current = undefined;
        if (followup.current && !controller.signal.aborted) {
          followup.current = false;
          void load();
        }
      }
    }
  }, [merge, scope, update]);

  const scheduleReload = useCallback((delay = RELOAD_DELAY_MS) => {
    if (!visibleRef.current) {
      stale.current = true;
      return;
    }
    window.clearTimeout(reloadTimer.current);
    reloadTimer.current = window.setTimeout(() => {
      reloadTimer.current = undefined;
      void reload();
    }, delay);
  }, [reload]);

  /** Reload one person completely, e.g. after a stale accept. */
  const refreshPerson = useCallback(async (id: number, notice?: string) => {
    const person = stateRef.current.persons.find((item) => item.person_id === id);
    const groupLimit = Math.min(200, Math.max(BATCH_GROUP_PAGE, person?.groups.length ?? 0));
    try {
      const result = await fetchPersonBatchSuggestions({ personId: id, limit: 1, groupLimit });
      const entry = result.reviewable ? result.items.find((item) => item.person_id === id) : undefined;
      update((current) => {
        if (!entry) {
          const persons = current.persons.filter((item) => item.person_id !== id);
          return { ...current, persons, activeId: current.activeId === id ? persons[0]?.person_id ?? null : current.activeId };
        }
        const next = { ...toPerson(entry), notice };
        const excluded = current.exclusions[id];
        const exclusions = excluded
          ? { ...current.exclusions, [id]: keepExclusions(excluded, next.groups, next.groups.length >= next.group_count) }
          : current.exclusions;
        const exists = current.persons.some((item) => item.person_id === id);
        const persons = exists ? current.persons.map((item) => item.person_id === id ? next : item) : [next, ...current.persons];
        return { ...current, persons, exclusions };
      });
    } catch (error) {
      callbacks.current.onMessage("error", error instanceof Error ? error.message : "Die Sammelvorschläge konnten nicht geladen werden.");
    }
  }, [update]);

  const loadMoreGroups = useCallback(async (id: number) => {
    const person = stateRef.current.persons.find((item) => item.person_id === id);
    if (!person || person.loadingGroups || person.nextGroupOffset >= person.group_count) return;
    const patch = (change: Partial<BatchPerson>) => update((current) => ({
      ...current, persons: current.persons.map((item) => item.person_id === id ? { ...item, ...change } : item),
    }));
    patch({ loadingGroups: true, groupError: undefined });
    try {
      const result = await fetchPersonBatchSuggestions({
        personId: id, limit: 1, groupLimit: BATCH_GROUP_PAGE, groupOffset: person.nextGroupOffset,
      });
      const entry = result.reviewable ? result.items.find((item) => item.person_id === id) : undefined;
      if (!entry || entry.token !== person.token) {
        await refreshPerson(id, entry ? "Die Vorschläge für diese Person wurden aktualisiert. Deine Abwahl bleibt erhalten." : undefined);
        return;
      }
      update((current) => ({
        ...current,
        persons: current.persons.map((item) => item.person_id === id ? {
          ...item, loadingGroups: false, group_count: entry.group_count, face_count: entry.face_count,
          groups: appendGroups(item.groups, entry.groups),
          nextGroupOffset: entry.group_offset + entry.groups.length,
        } : item),
      }));
    } catch (error) {
      patch({ loadingGroups: false, groupError: error instanceof Error ? error.message : "Weitere Gruppen konnten nicht geladen werden." });
    }
  }, [refreshPerson, update]);

  const loadMorePersons = useCallback(async () => {
    const current = stateRef.current;
    try {
      const result = await fetchPersonBatchSuggestions({
        personId: scope, limit: BATCH_PERSON_PAGE, offset: current.persons.length + inFlight.current.size,
        groupLimit: BATCH_GROUP_PAGE,
      });
      if (!result.reviewable) return;
      update((latest) => {
        const known = new Set(latest.persons.map((person) => person.person_id));
        const added = result.items.filter((item) => !known.has(item.person_id) && !inFlight.current.has(item.person_id)).map(toPerson);
        return { ...latest, persons: [...latest.persons, ...added], total: Math.max(latest.total, result.total) };
      });
    } catch (error) {
      callbacks.current.onMessage("error", error instanceof Error ? error.message : "Weitere Personen konnten nicht geladen werden.");
    }
  }, [scope, update]);

  const setActive = useCallback((id: number) => update((current) => ({ ...current, activeId: id })), [update]);

  const toggleFace = useCallback((id: number, faceId: number) => update((current) => ({
    ...current, exclusions: { ...current.exclusions, [id]: toggleFaceExclusion(current.exclusions[id] ?? EMPTY_SET, faceId) },
  })), [update]);

  const toggleGroup = useCallback((id: number, group: PersonBatchGroup) => update((current) => ({
    ...current, exclusions: { ...current.exclusions, [id]: toggleGroupExclusion(current.exclusions[id] ?? EMPTY_SET, group) },
  })), [update]);

  const markUnavailable = useCallback((faceId: number) => update((current) => current.unavailable.has(faceId) ? current
    : { ...current, unavailable: new Set([...current.unavailable, faceId]) }), [update]);

  const retryUnavailable = useCallback((faceIds: number[]) => update((current) => {
    const unavailable = new Set(current.unavailable);
    faceIds.forEach((id) => unavailable.delete(id));
    return { ...current, unavailable };
  }), [update]);

  const skip = useCallback((id: number) => {
    skipped.current = [...skipped.current.filter((item) => item !== id), id];
    update((current) => {
      const person = current.persons.find((item) => item.person_id === id);
      if (!person) return current;
      const persons = [...current.persons.filter((item) => item.person_id !== id), person];
      const index = current.persons.indexOf(person);
      const next = current.persons[index + 1] ?? persons[0];
      return { ...current, persons, activeId: next?.person_id ?? null };
    });
  }, [update]);

  /** Accept the person's selection. The queue moves on at once; the write runs in order behind earlier ones. */
  const accept = useCallback((id: number) => {
    const current = stateRef.current;
    const person = current.persons.find((item) => item.person_id === id);
    if (!person) return false;
    const excluded = current.exclusions[id] ?? EMPTY_SET;
    const faces = selectedBatchFaces(person.groups, excluded, current.unavailable);
    if (!faces.length || blockingConflictFaces(person.conflict?.conflicts, new Set(faces)).size) return false;
    inFlight.current.add(id);
    update((latest) => {
      const index = latest.persons.findIndex((item) => item.person_id === id);
      const persons = latest.persons.filter((item) => item.person_id !== id);
      const next = latest.persons[index + 1] ?? persons[0];
      return { ...latest, persons, activeId: next?.person_id ?? null, total: Math.max(0, latest.total - 1) };
    });
    const restore = (change: Partial<BatchPerson>) => update((latest) => {
      const persons = [{ ...person, ...change }, ...latest.persons.filter((item) => item.person_id !== id)];
      return { ...latest, persons, activeId: id, total: latest.total + 1 };
    });
    writes.current = writes.current.then(async () => {
      const write = echo.begin("accept_person_batch_suggestions");
      try {
        const result = await acceptPersonBatchSuggestions({ person_id: id, token: person.token, face_ids: faces });
        callbacks.current.onAccepted({ personName: person.person_name, count: result.accepted_count, historyAction: result.history_action });
      } catch (error) {
        inFlight.current.delete(id);
        if (error instanceof PersonSuggestionPhotoConflict) {
          restore({ conflict: error, notice: undefined });
        } else if (error instanceof StalePersonBatch) {
          restore({ notice: undefined });
          await refreshPerson(id, `${error.message} Deine Abwahl bleibt erhalten.`);
        } else {
          restore({});
          callbacks.current.onMessage("error", error instanceof Error ? error.message : "Die Gesichter konnten nicht zugeordnet werden.");
        }
      } finally {
        inFlight.current.delete(id);
        echo.settle(write, ["batch"]);
        scheduleReload();
      }
    });
    return true;
  }, [echo, refreshPerson, scheduleReload, update]);

  /** Stop proposing the excluded faces for this person (permanent, not undoable). */
  const dismissExcluded = useCallback(async (id: number) => {
    const current = stateRef.current;
    const person = current.persons.find((item) => item.person_id === id);
    if (!person) return false;
    const faces = excludedBatchFaces(person.groups, current.exclusions[id] ?? EMPTY_SET);
    if (!faces.length) return false;
    const write = echo.begin("dismiss_person_batch_suggestions");
    try {
      const dismissed = await dismissPersonBatchSuggestions(id, faces);
      update((latest) => {
        const persons = latest.persons.flatMap((item) => {
          if (item.person_id !== id) return [item];
          const groups = withoutFaces(item.groups, faces);
          const faceCount = Math.max(0, item.face_count - faces.length);
          return faceCount > 0 ? [{ ...item, groups, face_count: faceCount, conflict: undefined }] : [];
        });
        const exclusions = { ...latest.exclusions };
        delete exclusions[id];
        const activeId = persons.some((item) => item.person_id === latest.activeId) ? latest.activeId : persons[0]?.person_id ?? null;
        return { ...latest, persons, exclusions, activeId };
      });
      callbacks.current.onMessage("success", dismissed === 1
        ? "Ein Gesicht wird dieser Person nicht mehr vorgeschlagen."
        : `${faces.length} Gesichter werden dieser Person nicht mehr vorgeschlagen.`);
      echo.settle(write, ["batch"]);
      if (stateRef.current.persons.some((item) => item.person_id === id)) await refreshPerson(id);
      return true;
    } catch (error) {
      callbacks.current.onMessage("error", error instanceof Error ? error.message : "Die Gesichter konnten nicht abgelehnt werden.");
      return false;
    }
  }, [echo, refreshPerson, update]);

  // First load, and catch-up when the batch becomes visible again.
  useEffect(() => {
    if (!enabled) return;
    if (!stateRef.current.loaded || (visible && stale.current)) void reload();
  }, [enabled, reload, visible]);

  useEffect(() => {
    if (!enabled) return;
    const unsubscribeSuggestions = subscribeToTopic("person-suggestions", () => scheduleReload(EVENT_RELOAD_DELAY_MS));
    const unsubscribeClusters = subscribeToTopic<ClustersEvent>("clusters", (event) => {
      const reason = event?.reason;
      echo.note(reason);
      if (reason === "background_progress" || reason === "library_identity") return;
      if (reason === "database_import") {
        request.current?.abort();
        request.current = undefined;
        inFlight.current.clear();
        skipped.current = [];
        setState(INITIAL);
        stateRef.current = INITIAL;
        stale.current = true;
        scheduleReload(EVENT_RELOAD_DELAY_MS);
        return;
      }
      if (echo.shouldSkip("batch", reason)) return;
      scheduleReload(EVENT_RELOAD_DELAY_MS);
    });
    let disconnected = false;
    const unsubscribeConnection = subscribeToConnectionStatus((status) => {
      if (status !== "open") disconnected = true;
      else if (disconnected) {
        disconnected = false;
        scheduleReload(EVENT_RELOAD_DELAY_MS);
      }
    });
    return () => {
      unsubscribeSuggestions();
      unsubscribeClusters();
      unsubscribeConnection();
      window.clearTimeout(reloadTimer.current);
    };
  }, [echo, enabled, scheduleReload]);

  // Without the live stream, check now and then whether the pending pass has finished.
  const waiting = state.pending || !state.loaded || Boolean(state.error);
  useEffect(() => {
    if (!enabled || !visible || !waiting) return;
    const timer = window.setInterval(() => {
      if (!document.hidden && getConnectionStatus() !== "open") void reload();
    }, BATCH_POLL_MS);
    return () => window.clearInterval(timer);
  }, [enabled, reload, visible, waiting]);

  useEffect(() => () => {
    request.current?.abort();
    request.current = undefined;
    followup.current = false;
    stale.current = true;
  }, []);

  // A different person scope is a different list.
  const loadedScope = useRef(scope);
  useEffect(() => {
    if (loadedScope.current === scope) return;
    loadedScope.current = scope;
    request.current?.abort();
    request.current = undefined;
    inFlight.current.clear();
    skipped.current = [];
    setState(INITIAL);
    stateRef.current = INITIAL;
    stale.current = true;
    if (enabled) void reload();
  }, [enabled, reload, scope]);

  const active = useMemo(() => state.persons.find((person) => person.person_id === state.activeId) ?? state.persons[0],
    [state.activeId, state.persons]);

  return {
    state, active, reload, loadMoreGroups, loadMorePersons, setActive, toggleFace, toggleGroup, markUnavailable,
    retryUnavailable, skip, accept, dismissExcluded, loadedFaceCount,
  };
}

export type PersonBatchController = ReturnType<typeof usePersonBatchSuggestions>;
