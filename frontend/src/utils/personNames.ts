import { useMemo, useSyncExternalStore } from "react";
import { fetchPersonsRaw, onPersonsInvalidated } from "./api";
import {
  type ClustersEvent,
  getVerifiedWorkspaceLibraryId,
  subscribeToTopic,
  subscribeToVerifiedLibraryIdentity,
} from "./events";
import { personListChanged } from "./personEvents";
import { PersonIndex, toPersonRecord, type PersonRecord } from "./personNameCore";

export * from "./personNameCore";

/**
 * Person store: one `GET /api/persons` per verified library, reloaded when a
 * `clusters` event carries a new person list revision, library switch and person mutation. The server computes the
 * unique display name (`label`); this module only looks it up. Lookups use the
 * exact `name` first, then its normalised key. The "Unbekannt" placeholder
 * bypasses the store.
 */

interface Snapshot {
  index: PersonIndex;
  /** False until the first load of the current library finished (or failed). */
  ready: boolean;
}

let snapshot: Snapshot = { index: new PersonIndex(), ready: false };
const listeners = new Set<() => void>();
let started = false;
let stops: Array<() => void> = [];
let generation = 0;
let inflight: Promise<PersonRecord[]> | null = null;
let dirty = false;
let loadedLibraryId: string | undefined;
/** Revision of the person list behind the snapshot (`X-Persons-Revision`). */
let loadedRevision: string | undefined;

function publish(next: Snapshot) {
  snapshot = next;
  for (const listener of listeners) listener();
}

function runLoad(): Promise<PersonRecord[]> {
  if (inflight) {
    dirty = true;
    return inflight;
  }
  const current = generation;
  const request: Promise<PersonRecord[]> = fetchPersonsRaw()
    .then(({ items, revision }) => {
      if (current !== generation) return snapshot.index.persons as PersonRecord[];
      const records = items
        .filter((item) => item && typeof item.name === "string")
        .map(toPersonRecord);
      loadedLibraryId = getVerifiedWorkspaceLibraryId();
      loadedRevision = revision;
      publish({ index: new PersonIndex(records), ready: true });
      return records;
    })
    .catch((error) => {
      // Show full names instead of waiting forever; the next event retries.
      if (current === generation && !snapshot.ready)
        publish({ index: snapshot.index, ready: true });
      throw error;
    })
    .finally(() => {
      if (inflight === request) inflight = null;
      // A stale request leaves the flag to the current library's request.
      if (dirty && current === generation) {
        dirty = false;
        void runLoad().catch(() => undefined);
      }
    });
  inflight = request;
  return request;
}

/** Reloads the person list; resolves with the fresh records. */
export function refreshPersons(): Promise<PersonRecord[]> {
  return runLoad();
}

function resetForLibrary() {
  generation += 1;
  inflight = null;
  dirty = false;
  loadedLibraryId = undefined;
  loadedRevision = undefined;
  publish({ index: new PersonIndex(), ready: false });
}

/** Starts the lifecycle (idempotent). Called from the app shell and by the hooks. */
export function startPersonStore(): void {
  if (started) return;
  started = true;
  stops = [
    // Reload only when the person list revision moved (or, without one, the reason can change persons).
    subscribeToTopic<ClustersEvent>("clusters", (event) => {
      if (personListChanged(event, loadedRevision)) void runLoad().catch(() => undefined);
    }),
    subscribeToVerifiedLibraryIdentity((id) => {
      if (loadedLibraryId !== undefined && loadedLibraryId !== id) resetForLibrary();
      void runLoad().catch(() => undefined);
    }),
    onPersonsInvalidated(() => {
      if (started) void runLoad().catch(() => undefined);
    }),
  ];
  void runLoad().catch(() => undefined);
}

/** Test and teardown hook. */
export function stopPersonStore(): void {
  stops.forEach((stop) => stop());
  stops = [];
  started = false;
  resetForLibrary();
}

function subscribe(listener: () => void) {
  startPersonStore();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const getSnapshot = () => snapshot;

export function usePersonStore(): Snapshot {
  return useSyncExternalStore(subscribe, getSnapshot);
}

/** True once the store finished its first load; face badges wait for it. */
export function usePersonStoreReady(): boolean {
  return usePersonStore().ready;
}

/** All persons of the library, in server order. Empty while loading. */
export function usePersons(): readonly PersonRecord[] {
  return usePersonStore().index.persons;
}

export interface PersonNameInfo {
  label: string;
  fullName: string;
  person: PersonRecord | undefined;
}

export function usePersonName(name: string | null | undefined): PersonNameInfo {
  const { index } = usePersonStore();
  return useMemo(() => {
    const full = name ?? "";
    const person = index.find(full);
    return { label: person?.label ?? full, fullName: person?.name ?? full, person };
  }, [index, name]);
}

/** Display name for text outside React (toasts, aria texts). */
export function personLabel(name: string): string {
  return snapshot.index.label(name);
}

/** Returns a stable lookup for many names at once. */
export function usePersonLabeler(): (name: string) => string {
  const { index } = usePersonStore();
  return useMemo(() => (name: string) => index.label(name), [index]);
}

export function findPerson(name: string | null | undefined): PersonRecord | undefined {
  return snapshot.index.find(name);
}

/** Like `GET /api/persons`, but served by the store. Waits for fresh data after mutations. */
export async function listPersons(): Promise<PersonRecord[]> {
  startPersonStore();
  if (inflight) {
    let records = await inflight;
    while (inflight) records = await inflight;
    return records;
  }
  if (snapshot.ready) return snapshot.index.persons as PersonRecord[];
  return await runLoad();
}
