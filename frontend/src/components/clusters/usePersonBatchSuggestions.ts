import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  acceptPersonBatchSuggestions,
  dismissPersonBatchSuggestions,
  fetchPersonBatchSuggestions,
  type FaceHistoryAction,
  type PersonBatchEntry,
  type PersonBatchReferences,
  type PersonBatchGroup,
  PersonSuggestionPhotoConflict,
  StalePersonBatch,
} from "../../utils/api";
import {
  type ClustersEvent,
  subscribeToConnectionStatus,
  subscribeToTopic,
} from "../../utils/events";
import type { EchoFilter } from "../../utils/refreshCoalescing";
import {
  appendGroups,
  applyPartialAccept,
  blockingConflictFaces,
  excludedBatchFaces,
  isSettledEntry,
  keepExclusions,
  MAX_BATCH_ACCEPT_FACES,
  openFacesAfterAccept,
  orderByPinned,
  planAcceptChunks,
  restrictToFaces,
  selectedBatchFaces,
  toggleFaceExclusion,
  toggleGroupExclusion,
  withoutFaces,
} from "./personBatchSelection";

export const BATCH_PERSON_PAGE = 10;
export const BATCH_GROUP_PAGE = 40;
/** Page size and parallel requests when loading a person's remaining groups for „accept all“. */
const FULL_GROUP_PAGE = 200;
const FULL_GROUP_CONCURRENCY = 3;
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

/** An accept running in the background after the queue has moved on. */
export interface BatchProgress {
  personName: string;
  phase: "waiting" | "loading" | "saving";
  done: number;
  total: number;
}

export type BatchAcceptScope = "all" | "viewed";

export interface BatchState {
  loaded: boolean;
  loading: boolean;
  error: string | null;
  pending: boolean;
  reviewable: boolean;
  total: number;
  persons: BatchPerson[];
  /** Voting captures of the scoped person; only set for a person-scoped, reviewable answer. */
  references: PersonBatchReferences | null;
  activeId: number | null;
  exclusions: Readonly<Record<number, ReadonlySet<number>>>;
  unavailable: ReadonlySet<number>;
  progress: Readonly<Record<number, BatchProgress>>;
}

export interface BatchAccepted {
  personName: string;
  count: number;
  /** Only set when the faces were assigned in one undoable step. */
  historyAction: FaceHistoryAction | null;
  /** Number of saved steps; more than one when the selection exceeded one call. */
  parts: number;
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
  loaded: false,
  loading: false,
  error: null,
  pending: false,
  reviewable: false,
  total: 0,
  persons: [],
  references: null,
  activeId: null,
  exclusions: {},
  unavailable: EMPTY_SET,
  progress: {},
};

function toPerson(entry: PersonBatchEntry): BatchPerson {
  return { ...entry, nextGroupOffset: entry.group_offset + entry.groups.length };
}

export function usePersonBatchSuggestions({
  enabled,
  visible,
  personId,
  echo,
  onAccepted,
  onMessage,
}: Options) {
  const [state, setState] = useState<BatchState>(INITIAL);
  const stateRef = useRef(state);
  stateRef.current = state;
  const callbacks = useRef({ onAccepted, onMessage });
  callbacks.current = { onAccepted, onMessage };
  const inFlight = useRef(new Set<number>());
  // Accepted persons stay hidden while the batch still lists only faces the reviewer left out.
  const settled = useRef(new Map<number, { token: string; faces: ReadonlySet<number> }>());
  const skipped = useRef<number[]>([]);
  // Persons whose accept only covered part of their faces stay listed (with fewer faces) while it is written.
  const keptInFlight = useRef(new Set<number>());
  /** Displayed order while the reviewer keeps working on a partly accepted person (#315). */
  const pinned = useRef<{ personId: number; order: number[] } | null>(null);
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

  /** Accepts running for persons that are no longer listed. */
  const unlistedInFlight = useCallback(() => inFlight.current.size - keptInFlight.current.size, []);

  /** True while the listed person only holds faces settled by an earlier accept of the same snapshot. */
  const hidden = useCallback((item: PersonBatchEntry) => {
    const entry = settled.current.get(item.person_id);
    if (!entry) return false;
    if (entry.token !== item.token) {
      settled.current.delete(item.person_id);
      return false;
    }
    return isSettledEntry(item, entry);
  }, []);

  /** Merge a fresh first page into the queue without disturbing the person being reviewed. */
  const merge = useCallback(
    (items: PersonBatchEntry[], meta: Pick<BatchState, "pending" | "reviewable" | "total">) => {
      update((current) => {
        const previous = new Map(current.persons.map((person) => [person.person_id, person]));
        const persons: BatchPerson[] = [];
        const exclusions: Record<number, ReadonlySet<number>> = { ...current.exclusions };
        for (const item of items) {
          if (inFlight.current.has(item.person_id)) {
            // A partly accepted person stays where it is until its write has finished.
            const kept = keptInFlight.current.has(item.person_id)
              ? previous.get(item.person_id)
              : undefined;
            if (kept) persons.push(kept);
            continue;
          }
          if (hidden(item)) continue;
          const before = previous.get(item.person_id);
          if (before && before.token === item.token && item.person_id === current.activeId) {
            // Same snapshot: keep the loaded pages and the reviewer's place.
            persons.push({ ...before, face_count: item.face_count, group_count: item.group_count });
            continue;
          }
          const next = toPerson(item);
          if (before && before.token !== item.token && item.person_id === current.activeId) {
            next.notice =
              "Die Vorschläge für diese Person wurden aktualisiert. Deine Abwahl bleibt erhalten.";
          }
          const excluded = exclusions[item.person_id];
          if (excluded)
            exclusions[item.person_id] = keepExclusions(
              excluded,
              next.groups,
              next.groups.length >= next.group_count,
            );
          persons.push(next);
        }
        // A person still being reviewed stays even if the first page no longer reaches it.
        const active = current.activeId === null ? undefined : previous.get(current.activeId);
        if (
          active &&
          !persons.some((person) => person.person_id === active.person_id) &&
          !inFlight.current.has(active.person_id) &&
          current.total > persons.length &&
          items.length >= BATCH_PERSON_PAGE
        ) {
          persons.push(active);
        }
        const skippedOrder = new Map(skipped.current.map((id, index) => [id, index]));
        if (
          pinned.current &&
          !persons.some((person) => person.person_id === pinned.current?.personId)
        )
          pinned.current = null;
        const ordered = orderByPinned(persons, pinned.current?.order ?? null);
        ordered.sort(
          (left, right) =>
            (skippedOrder.get(left.person_id) ?? -1) - (skippedOrder.get(right.person_id) ?? -1),
        );
        persons.splice(0, persons.length, ...ordered);
        const activeId =
          current.activeId !== null &&
          persons.some((person) => person.person_id === current.activeId)
            ? current.activeId
            : (persons[0]?.person_id ?? null);
        return {
          ...current,
          ...meta,
          loaded: true,
          loading: false,
          error: null,
          persons,
          activeId,
          exclusions,
        };
      });
    },
    [hidden, update],
  );

  const reload = useCallback(
    async function load(): Promise<void> {
      if (request.current) {
        followup.current = true;
        return;
      }
      const controller = new AbortController();
      request.current = controller;
      stale.current = false;
      update((current) => ({ ...current, loading: true }));
      try {
        const loadedPersons = stateRef.current.persons.length + unlistedInFlight();
        const result = await fetchPersonBatchSuggestions(
          {
            personId: scope,
            limit: Math.min(50, Math.max(BATCH_PERSON_PAGE, loadedPersons)),
            groupLimit: BATCH_GROUP_PAGE,
          },
          controller.signal,
        );
        if (controller.signal.aborted) return;
        const items = result.reviewable ? result.items : [];
        const hiddenCount = items.filter(
          (item) => !inFlight.current.has(item.person_id) && hidden(item),
        ).length;
        merge(items, {
          pending: result.pending,
          reviewable: result.reviewable,
          total: Math.max(0, result.total - unlistedInFlight() - hiddenCount),
        });
        const references =
          result.reviewable && scope !== undefined && result.references?.person_id === scope
            ? result.references
            : null;
        update((current) => ({ ...current, references }));
      } catch (error) {
        if (controller.signal.aborted) return;
        update((current) => ({
          ...current,
          loading: false,
          error:
            error instanceof Error
              ? error.message
              : "Die Sammelvorschläge konnten nicht geladen werden.",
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
    },
    [hidden, merge, scope, unlistedInFlight, update],
  );

  const scheduleReload = useCallback(
    (delay = RELOAD_DELAY_MS, force = false) => {
      // Out of sight a settled list only becomes outdated. A list that still waits for the
      // computation (or failed) is reloaded, or its tab keeps saying „wird berechnet …“ after the
      // result is ready.
      const current = stateRef.current;
      const needsAnswer = !current.loaded || current.pending || Boolean(current.error);
      if (!visibleRef.current && !force && !needsAnswer) {
        stale.current = true;
        return;
      }
      window.clearTimeout(reloadTimer.current);
      reloadTimer.current = window.setTimeout(() => {
        reloadTimer.current = undefined;
        void reload();
      }, delay);
    },
    [reload],
  );

  /** Reload one person completely, e.g. after a stale accept. */
  const refreshPerson = useCallback(
    async (id: number, notice?: string) => {
      const person = stateRef.current.persons.find((item) => item.person_id === id);
      const groupLimit = Math.min(200, Math.max(BATCH_GROUP_PAGE, person?.groups.length ?? 0));
      try {
        const result = await fetchPersonBatchSuggestions({ personId: id, limit: 1, groupLimit });
        const entry = result.reviewable
          ? result.items.find((item) => item.person_id === id)
          : undefined;
        update((current) => {
          if (!entry) {
            const persons = current.persons.filter((item) => item.person_id !== id);
            return {
              ...current,
              persons,
              activeId:
                current.activeId === id ? (persons[0]?.person_id ?? null) : current.activeId,
            };
          }
          const next = { ...toPerson(entry), notice };
          const excluded = current.exclusions[id];
          const exclusions = excluded
            ? {
                ...current.exclusions,
                [id]: keepExclusions(excluded, next.groups, next.groups.length >= next.group_count),
              }
            : current.exclusions;
          const exists = current.persons.some((item) => item.person_id === id);
          const persons = exists
            ? current.persons.map((item) => (item.person_id === id ? next : item))
            : [next, ...current.persons];
          return { ...current, persons, exclusions };
        });
      } catch (error) {
        callbacks.current.onMessage(
          "error",
          error instanceof Error
            ? error.message
            : "Die Sammelvorschläge konnten nicht geladen werden.",
        );
      }
    },
    [update],
  );

  const loadMoreGroups = useCallback(
    async (id: number) => {
      const person = stateRef.current.persons.find((item) => item.person_id === id);
      if (
        !person ||
        person.loadingGroups ||
        person.nextGroupOffset >= person.group_count ||
        inFlight.current.has(id)
      )
        return;
      const patch = (change: Partial<BatchPerson>) =>
        update((current) => ({
          ...current,
          persons: current.persons.map((item) =>
            item.person_id === id ? { ...item, ...change } : item,
          ),
        }));
      patch({ loadingGroups: true, groupError: undefined });
      try {
        const result = await fetchPersonBatchSuggestions({
          personId: id,
          limit: 1,
          groupLimit: BATCH_GROUP_PAGE,
          groupOffset: person.nextGroupOffset,
        });
        const entry = result.reviewable
          ? result.items.find((item) => item.person_id === id)
          : undefined;
        if (!entry || entry.token !== person.token) {
          await refreshPerson(
            id,
            entry
              ? "Die Vorschläge für diese Person wurden aktualisiert. Deine Abwahl bleibt erhalten."
              : undefined,
          );
          return;
        }
        update((current) => ({
          ...current,
          persons: current.persons.map((item) =>
            item.person_id === id
              ? {
                  ...item,
                  loadingGroups: false,
                  group_count: entry.group_count,
                  face_count: entry.face_count,
                  groups: appendGroups(item.groups, entry.groups),
                  nextGroupOffset: entry.group_offset + entry.groups.length,
                }
              : item,
          ),
        }));
      } catch (error) {
        patch({
          loadingGroups: false,
          groupError:
            error instanceof Error
              ? error.message
              : "Weitere Gruppen konnten nicht geladen werden.",
        });
      }
    },
    [refreshPerson, update],
  );

  const loadMorePersons = useCallback(async () => {
    const current = stateRef.current;
    try {
      const result = await fetchPersonBatchSuggestions({
        personId: scope,
        limit: BATCH_PERSON_PAGE,
        offset: current.persons.length + unlistedInFlight(),
        groupLimit: BATCH_GROUP_PAGE,
      });
      if (!result.reviewable) return;
      update((latest) => {
        const known = new Set(latest.persons.map((person) => person.person_id));
        const added = result.items
          .filter(
            (item) =>
              !known.has(item.person_id) && !inFlight.current.has(item.person_id) && !hidden(item),
          )
          .map(toPerson);
        return {
          ...latest,
          persons: [...latest.persons, ...added],
          total: Math.max(latest.total, result.total),
        };
      });
    } catch (error) {
      callbacks.current.onMessage(
        "error",
        error instanceof Error ? error.message : "Weitere Personen konnten nicht geladen werden.",
      );
    }
  }, [hidden, scope, unlistedInFlight, update]);

  /** Undo and redo change what an earlier accept settled; listed persons must not stay hidden. */
  const forgetSettled = useCallback(() => {
    settled.current.clear();
  }, []);

  const setActive = useCallback(
    (id: number) => {
      if (pinned.current && pinned.current.personId !== id) pinned.current = null;
      update((current) => ({ ...current, activeId: id }));
    },
    [update],
  );

  const toggleFace = useCallback(
    (id: number, faceId: number) =>
      update((current) => ({
        ...current,
        exclusions: {
          ...current.exclusions,
          [id]: toggleFaceExclusion(current.exclusions[id] ?? EMPTY_SET, faceId),
        },
      })),
    [update],
  );

  const toggleGroup = useCallback(
    (id: number, group: PersonBatchGroup) =>
      update((current) => ({
        ...current,
        exclusions: {
          ...current.exclusions,
          [id]: toggleGroupExclusion(current.exclusions[id] ?? EMPTY_SET, group),
        },
      })),
    [update],
  );

  const markUnavailable = useCallback(
    (faceId: number) =>
      update((current) =>
        current.unavailable.has(faceId)
          ? current
          : { ...current, unavailable: new Set([...current.unavailable, faceId]) },
      ),
    [update],
  );

  const retryUnavailable = useCallback(
    (faceIds: number[]) =>
      update((current) => {
        const unavailable = new Set(current.unavailable);
        faceIds.forEach((id) => unavailable.delete(id));
        return { ...current, unavailable };
      }),
    [update],
  );

  const skip = useCallback(
    (id: number) => {
      pinned.current = null;
      skipped.current = [...skipped.current.filter((item) => item !== id), id];
      update((current) => {
        const person = current.persons.find((item) => item.person_id === id);
        if (!person) return current;
        const persons = [...current.persons.filter((item) => item.person_id !== id), person];
        const index = current.persons.indexOf(person);
        const next = current.persons[index + 1] ?? persons[0];
        return { ...current, persons, activeId: next?.person_id ?? null };
      });
    },
    [update],
  );

  const setProgress = useCallback(
    (id: number, progress: BatchProgress | null) =>
      update((current) => {
        const next = { ...current.progress };
        if (progress) next[id] = progress;
        else delete next[id];
        return { ...current, progress: next };
      }),
    [update],
  );

  /** All groups of the person: the loaded ones plus the remaining pages of the same snapshot. */
  const loadAllGroups = useCallback(async (person: BatchPerson) => {
    const offsets: number[] = [];
    for (
      let offset = person.nextGroupOffset;
      offset < person.group_count;
      offset += FULL_GROUP_PAGE
    )
      offsets.push(offset);
    const pages: PersonBatchGroup[][] = new Array(offsets.length);
    let next = 0;
    const worker = async () => {
      while (next < offsets.length) {
        const index = next++;
        const result = await fetchPersonBatchSuggestions({
          personId: person.person_id,
          limit: 1,
          groupLimit: FULL_GROUP_PAGE,
          groupOffset: offsets[index],
        });
        const entry = result.reviewable
          ? result.items.find((item) => item.person_id === person.person_id)
          : undefined;
        if (!entry || entry.token !== person.token)
          throw new StalePersonBatch("Die Vorschläge für diese Person wurden aktualisiert.");
        pages[index] = entry.groups;
      }
    };
    await Promise.all(
      Array.from({ length: Math.min(FULL_GROUP_CONCURRENCY, offsets.length) }, worker),
    );
    return pages.reduce<PersonBatchGroup[]>((all, page) => appendGroups(all, page), person.groups);
  }, []);

  /**
   * Accept the person's selection: by default every proposed face except the
   * excluded ones, also in groups not loaded yet; with "viewed" only the faces the
   * reviewer has looked at (`viewedFaces` is required for this scope). The queue
   * moves on at once, unless faces stay open: a partly accepted person keeps its place
   * with the remaining faces. The write runs in order behind earlier ones and is split
   * into several calls when it exceeds the server limit.
   */
  const accept = useCallback(
    (
      id: number,
      scope: BatchAcceptScope = "all",
      viewedFaces?: ReadonlySet<number>,
      expectedCount?: number,
    ) => {
      const current = stateRef.current;
      const person = current.persons.find((item) => item.person_id === id);
      if (!person || inFlight.current.has(id)) return false;
      const excluded = current.exclusions[id] ?? EMPTY_SET;
      const unavailable = current.unavailable;
      const pool =
        scope === "viewed"
          ? restrictToFaces(person.groups, viewedFaces ?? EMPTY_SET)
          : person.groups;
      const loadedSelection = selectedBatchFaces(pool, excluded, unavailable);
      const complete = person.nextGroupOffset >= person.group_count;
      if (
        (!loadedSelection.length && (scope === "viewed" || complete)) ||
        blockingConflictFaces(person.conflict?.conflicts, new Set(loadedSelection)).size
      )
        return false;
      const name = person.person_name;
      // Faces left open (unseen ones) keep the person in the queue; everything else settles it.
      const partial =
        scope === "viewed" &&
        openFacesAfterAccept(person, loadedSelection, excluded, unavailable) > 0;
      inFlight.current.add(id);
      if (partial) {
        keptInFlight.current.add(id);
        pinned.current = { personId: id, order: current.persons.map((item) => item.person_id) };
      } else if (pinned.current) {
        pinned.current = null;
      }
      update((latest) => {
        const waiting = {
          ...latest.progress,
          [id]: { personName: name, phase: "waiting" as const, done: 0, total: 0 },
        };
        if (partial)
          return {
            ...latest,
            persons: applyPartialAccept(latest.persons, id, loadedSelection),
            progress: waiting,
          };
        const index = latest.persons.findIndex((item) => item.person_id === id);
        const persons = latest.persons.filter((item) => item.person_id !== id);
        const next = latest.persons[index + 1] ?? persons[0];
        return {
          ...latest,
          persons,
          activeId: next?.person_id ?? null,
          total: Math.max(0, latest.total - 1),
          progress: waiting,
        };
      });
      const restore = (change: Partial<BatchPerson>) => {
        // A concurrent queue refresh must not hide a card restored for another decision
        // while the per-person snapshot is still being checked.
        if (inFlight.current.has(id)) keptInFlight.current.add(id);
        update((latest) => {
          const restored = { ...person, ...change };
          const listed = latest.persons.some((item) => item.person_id === id);
          const persons = listed
            ? latest.persons.map((item) => (item.person_id === id ? restored : item))
            : [restored, ...latest.persons];
          return {
            ...latest,
            persons,
            activeId: listed ? latest.activeId : id,
            total: listed ? latest.total : latest.total + 1,
          };
        });
      };
      writes.current = writes.current.then(async () => {
        const write = echo.begin("accept_person_batch_suggestions");
        let groups: PersonBatchGroup[] = pool;
        const accepted: number[] = [];
        let total = 0;
        try {
          if (scope === "all" && !complete) {
            setProgress(id, { personName: name, phase: "loading", done: 0, total: 0 });
            groups = await loadAllGroups(person);
          }
          const chunks = planAcceptChunks(groups, excluded, unavailable, MAX_BATCH_ACCEPT_FACES);
          total = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
          if (expectedCount !== undefined && total !== expectedCount) {
            const notice = "Die Auswahl hat sich geändert. Prüfe den Umfang und bestätige erneut.";
            restore({ notice });
            await refreshPerson(id, notice);
            return;
          }
          if (!total) {
            restore({ notice: "Es sind keine Gesichter mehr ausgewählt." });
            return;
          }
          const conflicts = blockingConflictFaces(
            person.conflict?.conflicts,
            new Set(chunks.flat()),
          );
          if (conflicts.size) {
            restore({
              groups: appendGroups(
                person.groups,
                groups.filter((group) => group.face_ids.some((faceId) => conflicts.has(faceId))),
              ),
            });
            return;
          }
          let historyAction: FaceHistoryAction | null = null;
          // Parts join the previous history entry while the server allows it; steps counts the entries written.
          let steps = 0;
          for (const chunk of chunks) {
            setProgress(id, { personName: name, phase: "saving", done: accepted.length, total });
            const result = await acceptPersonBatchSuggestions({
              person_id: id,
              token: person.token,
              face_ids: chunk,
              continue_history: historyAction?.id,
            });
            accepted.push(...chunk);
            if (result.history_action) {
              if (!historyAction || !result.history_continued) steps += 1;
              historyAction = result.history_action;
            }
          }
          // Everything this review covered is settled: accepted, or deliberately left out. Faces of a
          // partial accept that were never looked at stay proposals.
          const reviewed = new Set<number>(accepted);
          for (const group of scope === "all" ? groups : person.groups) {
            for (const faceId of group.face_ids) {
              if (scope === "all" || excluded.has(faceId) || unavailable.has(faceId))
                reviewed.add(faceId);
            }
          }
          settled.current.set(id, { token: person.token, faces: reviewed });
          callbacks.current.onAccepted({
            personName: name,
            count: accepted.length,
            historyAction: steps === 1 ? historyAction : null,
            parts: steps,
          });
          // The remaining groups are read again so that paging continues on the server's order.
          if (partial) await refreshPerson(id);
        } catch (error) {
          inFlight.current.delete(id);
          const partialWrite = accepted.length > 0;
          const done = partialWrite
            ? `${accepted.length.toLocaleString("de-DE")} von ${total.toLocaleString("de-DE")} Gesichtern wurden „${name}“ bereits zugeordnet. `
            : "";
          if (partialWrite)
            callbacks.current.onAccepted({
              personName: name,
              count: accepted.length,
              historyAction: null,
              parts: 0,
            });
          // After a partial accept, the server's group order no longer matches the loaded pages.
          const remaining = (list: PersonBatchGroup[]) => withoutFaces(list, accepted);
          const afterPartial = partialWrite
            ? {
                face_count: Math.max(0, person.face_count - accepted.length),
                group_count: remaining(groups).length,
                nextGroupOffset: complete ? person.nextGroupOffset : 0,
              }
            : {};
          if (error instanceof PersonSuggestionPhotoConflict) {
            const conflictFaces = new Set(error.conflicts.flat());
            const shown = appendGroups(
              remaining(person.groups),
              remaining(groups).filter((group) =>
                group.face_ids.some((faceId) => conflictFaces.has(faceId)),
              ),
            );
            restore({
              ...afterPartial,
              groups: shown,
              conflict: error,
              notice: done ? done.trim() : undefined,
            });
          } else if (error instanceof StalePersonBatch) {
            restore({ notice: undefined });
            await refreshPerson(id, `${done}${error.message} Deine Abwahl bleibt erhalten.`);
          } else {
            restore({
              ...afterPartial,
              groups: remaining(person.groups),
              notice: done ? done.trim() : undefined,
            });
            callbacks.current.onMessage(
              "error",
              `${done}${error instanceof Error ? error.message : "Die Gesichter konnten nicht zugeordnet werden."}`,
            );
          }
        } finally {
          inFlight.current.delete(id);
          keptInFlight.current.delete(id);
          setProgress(id, null);
          echo.settle(write, ["batch"]);
          // The caller usually leaves this view after accepting; learn the new state either way.
          scheduleReload(RELOAD_DELAY_MS, true);
        }
      });
      return true;
    },
    [echo, loadAllGroups, refreshPerson, scheduleReload, setProgress, update],
  );

  /** Stop proposing the excluded faces for this person (permanent, not undoable). */
  const dismissExcluded = useCallback(
    async (id: number) => {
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
            return faceCount > 0
              ? [{ ...item, groups, face_count: faceCount, conflict: undefined }]
              : [];
          });
          const exclusions = { ...latest.exclusions };
          delete exclusions[id];
          const activeId = persons.some((item) => item.person_id === latest.activeId)
            ? latest.activeId
            : (persons[0]?.person_id ?? null);
          return { ...latest, persons, exclusions, activeId };
        });
        callbacks.current.onMessage(
          "success",
          dismissed === 1
            ? "Ein Gesicht wird dieser Person nicht mehr vorgeschlagen."
            : `${faces.length} Gesichter werden dieser Person nicht mehr vorgeschlagen.`,
        );
        echo.settle(write, ["batch"]);
        if (stateRef.current.persons.some((item) => item.person_id === id)) await refreshPerson(id);
        return true;
      } catch (error) {
        callbacks.current.onMessage(
          "error",
          error instanceof Error ? error.message : "Die Gesichter konnten nicht abgelehnt werden.",
        );
        return false;
      }
    },
    [echo, refreshPerson, update],
  );

  // First load, and catch-up when the batch becomes visible again.
  useEffect(() => {
    if (!enabled) return;
    if (!stateRef.current.loaded || (visible && stale.current)) void reload();
  }, [enabled, reload, visible]);

  useEffect(() => {
    if (!enabled) return;
    const unsubscribeSuggestions = subscribeToTopic("person-suggestions", () =>
      scheduleReload(EVENT_RELOAD_DELAY_MS),
    );
    const unsubscribeClusters = subscribeToTopic<ClustersEvent>("clusters", (event) => {
      const reason = event?.reason;
      echo.note(reason);
      if (reason === "background_progress" || reason === "library_identity") return;
      // An undone accept brings the person back with the same token; nothing may stay hidden.
      if (reason === "undo_face_action" || reason === "redo_face_action") settled.current.clear();
      if (reason === "database_import") {
        request.current?.abort();
        request.current = undefined;
        inFlight.current.clear();
        keptInFlight.current.clear();
        pinned.current = null;
        settled.current.clear();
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

  // A pending snapshot may outlive an invalidation, even while the connection stays open.
  const waiting = state.pending || !state.loaded || Boolean(state.error);
  useEffect(() => {
    if (!enabled || !visible || !waiting) return;
    const refreshVisible = () => {
      if (!document.hidden && !request.current) void reload();
    };
    const timer = window.setInterval(refreshVisible, BATCH_POLL_MS);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [enabled, reload, visible, waiting]);

  useEffect(
    () => () => {
      request.current?.abort();
      request.current = undefined;
      followup.current = false;
      stale.current = true;
    },
    [],
  );

  // A different person scope is a different list.
  const loadedScope = useRef(scope);
  useEffect(() => {
    if (loadedScope.current === scope) return;
    loadedScope.current = scope;
    request.current?.abort();
    request.current = undefined;
    inFlight.current.clear();
    keptInFlight.current.clear();
    pinned.current = null;
    settled.current.clear();
    skipped.current = [];
    setState(INITIAL);
    stateRef.current = INITIAL;
    stale.current = true;
    if (enabled) void reload();
  }, [enabled, reload, scope]);

  const active = useMemo(
    () => state.persons.find((person) => person.person_id === state.activeId) ?? state.persons[0],
    [state.activeId, state.persons],
  );

  return {
    state,
    active,
    reload,
    loadMoreGroups,
    loadMorePersons,
    setActive,
    toggleFace,
    toggleGroup,
    markUnavailable,
    retryUnavailable,
    skip,
    accept,
    dismissExcluded,
    forgetSettled,
  };
}

export type PersonBatchController = ReturnType<typeof usePersonBatchSuggestions>;
