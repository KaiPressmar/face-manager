import { useLayoutEffect } from "react";
import { useApiResource } from "../../hooks/useApiResource";
import {
  fetchAssignmentReviewStatus,
  fetchFaceReviewGroups,
  type FaceReviewGroupSummary,
} from "../../utils/api";
import { getVerifiedWorkspaceLibraryId } from "../../utils/events";
import { fetchPersonDirectoryListing } from "../../utils/personDirectoryListApi";
import { usePersonStore } from "../../utils/personNames";
import { useAssignmentReviewActivity } from "./AssignmentReviewActivity";

export type ReviewCount = number | "–" | null;
export type ReviewTotals = Partial<
  Record<"directory" | "open" | "suggestions" | "archive" | "assignments", ReviewCount>
>;

// Active faces not yet in a group are not part of the archive.
export function archivedFaces(groups: readonly FaceReviewGroupSummary[]) {
  return groups.reduce(
    (sum, group) =>
      group.group_key === "not_face" || group.group_key === "unknown_person"
        ? sum + group.face_count
        : sum,
    0,
  );
}

// Reserve the last known totals while a lazy route is opening, within the same library only.
let lastTotals: { library?: string; values: ReviewTotals } | undefined;

export function useReviewTotals(current: string, counts?: ReviewTotals, loading = false) {
  const library = getVerifiedWorkspaceLibraryId();
  const key = library ?? "";
  const previous = library === lastTotals?.library ? lastTotals?.values : undefined;
  const people = usePersonStore();
  const activity = useAssignmentReviewActivity();
  const directory = useApiResource(
    key,
    (signal) => fetchPersonDirectoryListing({ limit: 1, signal }),
    {
      active: !loading && current === "assignments",
      topics: ["clusters", "person-suggestions"],
      debounceMs: 350,
    },
  );
  const groups = useApiResource(key, fetchFaceReviewGroups, {
    active: !loading && (current === "directory" || current === "assignments"),
    topics: ["clusters"],
    debounceMs: 350,
  });
  // Status is global, unlike a page of findings or the optional comparison modes.
  const scan = useApiResource(
    key + (activity ? ":running" : ":idle"),
    fetchAssignmentReviewStatus,
    {
      active: !loading,
      topics: ["clusters", "assignment-review"],
      debounceMs: 350,
    },
  );
  const status = scan.data;
  const assignments =
    scan.error || activity
      ? "–"
      : !status
        ? (previous?.assignments ?? null)
        : status.complete &&
            !status.pending &&
            Number.isSafeInteger(status.suggestions) &&
            status.suggestions >= 0
          ? status.suggestions
          : "–";
  const archive =
    counts?.archive ??
    (groups.error ? "–" : groups.data ? archivedFaces(groups.data) : (previous?.archive ?? null));
  const total =
    counts?.directory ??
    directory.data?.total ??
    (people.ready ? people.index.persons.length : (previous?.directory ?? null));
  const fallback = directory.error ? "–" : null;
  const open =
    counts?.open ?? directory.data?.review_counts?.open_groups ?? previous?.open ?? fallback;
  const suggestions =
    counts?.suggestions ??
    directory.data?.review_counts?.suggestions ??
    previous?.suggestions ??
    fallback;
  useLayoutEffect(() => {
    lastTotals = { library, values: { directory: total, open, suggestions, assignments, archive } };
  }, [library, total, open, suggestions, assignments, archive]);
  return { directory: total, open, suggestions, assignments, archive };
}
