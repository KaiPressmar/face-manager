/** Sort orders of the person directory. The server sorts, because it only sends one page at a time. */
export type DirectorySort = "name" | "faces";

export const DIRECTORY_SORTS: readonly { value: DirectorySort; label: string }[] = [
  { value: "name", label: "Name" },
  { value: "faces", label: "Anzahl Gesichter" },
];

export const DIRECTORY_SORT_STORAGE_KEY = "face-manager:person-directory-sort";

export function isDirectorySort(value: unknown): value is DirectorySort {
  return DIRECTORY_SORTS.some((sort) => sort.value === value);
}

type SortStorage = Pick<Storage, "getItem" | "setItem">;

/** The remembered order of this browser session; the name order when nothing valid is stored. */
/** The session storage, or undefined where the browser blocks it (reading the property itself throws). */
export function sessionSortStorage(): SortStorage | undefined {
  try {
    return typeof window === "undefined" ? undefined : window.sessionStorage;
  } catch {
    return undefined;
  }
}

export function readDirectorySort(storage: SortStorage | undefined): DirectorySort {
  try {
    const stored = storage?.getItem(DIRECTORY_SORT_STORAGE_KEY);
    return isDirectorySort(stored) ? stored : "name";
  } catch {
    return "name";
  }
}

export function writeDirectorySort(storage: SortStorage | undefined, sort: DirectorySort) {
  try {
    storage?.setItem(DIRECTORY_SORT_STORAGE_KEY, sort);
  } catch {
    // A blocked storage only means the choice is not remembered.
  }
}

/** The name order is the server default and is not sent. */
export function directorySortParam(sort: DirectorySort): string | undefined {
  return sort === "name" ? undefined : sort;
}
