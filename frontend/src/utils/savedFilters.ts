export interface PhotoFilter {
  search: string;
  folders: string[];
  persons: string[];
  statuses: string[];
  fromDate?: string;
  toDate?: string;
}

export interface ReviewFilter {
  view: "suggestions" | "open" | "people" | "archive";
  search: string;
}

export interface SavedFilter<T> {
  id: string;
  libraryId: string;
  name: string;
  filter: T;
}

export const MAX_SAVED_FILTERS = 60;
