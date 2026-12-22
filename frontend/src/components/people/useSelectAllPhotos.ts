import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { fetchImages, type FetchImagesParams } from "../../utils/api";

export type PhotoListQuery = Omit<FetchImagesParams, "limit" | "offset" | "signal" | "prefetch">;

/** "Alle Treffer wählen" collects at most this many photos. */
export const SELECT_ALL_CAP = 2000;
const SELECT_ALL_PAGE_SIZE = 200;

interface SelectionCallbacks {
  onComplete: (ids: number[]) => void;
  onError: (error: unknown) => void;
}

export function useSelectAllPhotos(query: PhotoListQuery, queryKey: string, enabled: boolean) {
  const [progress, setProgress] = useState<{ loaded: number; total: number } | null>(null);
  const current = useRef<AbortController | null>(null);

  const cancel = useCallback(() => {
    if (!current.current) return;
    current.current.abort();
    current.current = null;
    setProgress(null);
  }, []);

  useLayoutEffect(() => {
    setProgress(null);
    return () => {
      current.current?.abort();
      current.current = null;
    };
  }, [enabled, queryKey]);

  const selectAll = async (total: number, { onComplete, onError }: SelectionCallbacks) => {
    if (!enabled || current.current) return;
    const request = new AbortController();
    current.current = request;
    const expected = Math.min(total, SELECT_ALL_CAP);
    const ids: number[] = [];
    setProgress({ loaded: 0, total: expected });
    try {
      // Start at the first hit of the filter, not at the current timeline jump.
      while (ids.length < expected) {
        const page = await fetchImages({
          ...query,
          limit: Math.min(SELECT_ALL_PAGE_SIZE, expected - ids.length),
          offset: ids.length,
          signal: request.signal,
        });
        if (current.current !== request) return;
        ids.push(...page.items.map((image) => image.id));
        setProgress({ loaded: Math.min(ids.length, expected), total: expected });
        if (!page.has_more || page.items.length === 0) break;
      }
      onComplete(ids);
    } catch (error) {
      if (current.current === request) onError(error);
    } finally {
      if (current.current === request) {
        current.current = null;
        setProgress(null);
      }
    }
  };

  return { progress, cancel, selectAll };
}
