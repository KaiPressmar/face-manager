import { useEffect, useState } from "react";

import {
  fetchPersonSuggestion,
  type PersonSuggestion,
  type PersonSuggestionSummary,
} from "../../utils/api";

/**
 * One suggestion with all its faces. List pages leave the faces out, so a
 * proposal that is opened or accepted as a whole is read on its own.
 * `item` is set once read; null when the suggestion is no longer listed.
 */
export interface PersonSuggestionDetail {
  status: "idle" | "loading" | "ready" | "missing" | "error";
  item?: PersonSuggestion | null;
}

const IDLE: PersonSuggestionDetail = { status: "idle" };

export const hasSuggestionFaces = (
  item: PersonSuggestionSummary | undefined | null,
): item is PersonSuggestion => Array.isArray(item?.face_ids);

/**
 * `listed` is the suggestion as the loaded list shows it, if it is there.
 * Every list reload (`revision`) reads it again; meanwhile the last answer for
 * the same proposal stays, so nothing flickers.
 */
export function usePersonSuggestionDetail(
  clusterId: number | null,
  listed: PersonSuggestionSummary | undefined,
  revision: number,
): PersonSuggestionDetail {
  const [loaded, setLoaded] = useState<{
    key: string;
    clusterId: number;
    detail: PersonSuggestionDetail;
  }>();
  const listedComplete = hasSuggestionFaces(listed);
  const key =
    clusterId === null || listedComplete
      ? null
      : `${clusterId}:${listed?.proposal_token ?? ""}:${revision}`;

  useEffect(() => {
    if (key === null || clusterId === null) return;
    const controller = new AbortController();
    fetchPersonSuggestion(clusterId, controller.signal).then(
      (item) =>
        setLoaded({
          key,
          clusterId,
          detail: item ? { status: "ready", item } : { status: "missing", item: null },
        }),
      () => {
        if (!controller.signal.aborted) setLoaded({ key, clusterId, detail: { status: "error" } });
      },
    );
    return () => controller.abort();
  }, [clusterId, key]);

  if (clusterId === null) return IDLE;
  if (listedComplete) return { status: "ready", item: listed };
  if (loaded?.key === key) return loaded.detail;
  const previous = loaded?.clusterId === clusterId ? loaded.detail.item : undefined;
  if (previous && (!listed || previous.proposal_token === listed.proposal_token))
    return { status: "ready", item: previous };
  return { status: "loading" };
}
