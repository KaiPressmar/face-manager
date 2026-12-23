import { createPortal } from "react-dom";
import DialogFrame from "../shared/DialogFrame";
import { Icon } from "../shared/Icon";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { fetchImageTimeline, type ImageTimeline } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import type { PhotoListQuery } from "./useSelectAllPhotos";

/** "2024-03" as "März 2024". */
export function monthLabel(month: string) {
  const [year, number] = month.split("-").map(Number);
  return new Date(year, number - 1, 1).toLocaleDateString("de-DE", {
    month: "long",
    year: "numeric",
  });
}

const shortMonth = (month: string) =>
  new Date(2000, Number(month.slice(5, 7)) - 1, 1).toLocaleDateString("de-DE", { month: "short" });
const validMonth = (month: string | null): month is string =>
  month !== null && /^\d{4}-\d{2}$/.test(month);

interface PhotoTimelineFilterProps {
  /** Same filters as the photo list; the timeline follows its sort order. */
  query: PhotoListQuery;
  /** Changes with the list's filters, so a remembered timeline is not reused for another list. */
  filterKey: string;
  /** Starts the list at `offset`, the position of the first photo of `month` (null: photos without a file date). */
  onJump: (offset: number, month: string | null) => void;
}

/**
 * "Zeitleiste": jump to a month of a long photo list. Months are those of the file date
 * ("Dateidatum"), which is also the date the list is sorted by, not the capture date.
 */
export default function PhotoTimelineFilter({
  query,
  filterKey,
  onJump,
}: PhotoTimelineFilterProps) {
  const trigger = useRef<HTMLButtonElement>(null);
  const request = useRef<AbortController>();
  const queryRef = useRef(query);
  queryRef.current = query;
  const [state, setState] = useState<{
    status: "idle" | "loading" | "error";
    timeline?: ImageTimeline;
    message?: string;
  }>({ status: "idle" });
  const [open, setOpen] = useState(false);
  const headingId = useId();

  const load = async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setState((current) => ({ status: "loading", timeline: current.timeline }));
    try {
      const timeline = await fetchImageTimeline({ ...queryRef.current, signal: controller.signal });
      if (!controller.signal.aborted) setState({ status: "idle", timeline });
      return timeline;
    } catch (error) {
      if (!controller.signal.aborted) {
        setState({
          status: "error",
          message:
            error instanceof Error ? error.message : "Die Zeitleiste konnte nicht geladen werden.",
        });
      }
      return undefined;
    }
  };

  // The popover always shows the library as it is now; other filters make a remembered timeline wrong.
  useEffect(() => {
    request.current?.abort();
    setState({ status: "idle" });
    if (open) void load();
    return () => request.current?.abort();
  }, [filterKey, open]);

  const years = useMemo(() => {
    const groups = new Map<string, NonNullable<ImageTimeline["buckets"]>>();
    let undated: ImageTimeline["buckets"][number] | undefined;
    for (const bucket of state.timeline?.buckets ?? []) {
      if (!validMonth(bucket.month)) {
        undated ??= bucket;
        continue;
      }
      const year = bucket.month.slice(0, 4);
      groups.set(year, [...(groups.get(year) ?? []), bucket]);
    }
    return { groups: [...groups], undated };
  }, [state.timeline]);

  const jump = async (month: string | null) => {
    // Imports shift offsets: read the offset again right before the jump.
    const shownGeneration = state.timeline?.generation;
    const fresh = await load();
    if (!fresh) return;
    const bucket = fresh.buckets.find((entry) => entry.month === month);
    if (!bucket) {
      setState({
        status: "idle",
        timeline: fresh,
        message: "Die Zeitleiste hat sich geändert. Wähle den Monat noch einmal.",
      });
      return;
    }
    if (shownGeneration && fresh.generation !== shownGeneration)
      setState({ status: "idle", timeline: fresh });
    onJump(bucket.offset, month);
    setOpen(false);
  };

  return (
    <>
      <button
        ref={trigger}
        className="filter-bar__control"
        data-help-anchor="photo-timeline"
        type="button"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <Icon name="history" />
        Zeitleiste
      </button>
      {open &&
        createPortal(
          <div
            className="modal-backdrop"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) setOpen(false);
            }}
          >
            <DialogFrame
              title="Zeitleiste"
              className="library-timeline"
              onClose={() => setOpen(false)}
              returnFocusRef={trigger}
              describedBy={headingId}
            >
              <div className="library-timeline__panel" role="group" aria-labelledby={headingId}>
                <p id={headingId} className="library-timeline__hint">
                  Springt zu einem Monat des <strong>Dateidatums</strong>, nach dem diese Liste
                  sortiert ist. Das Aufnahmedatum der Kamera kann abweichen.
                </p>
                {state.status === "loading" && !state.timeline && (
                  <p role="status">Zeitleiste wird geladen …</p>
                )}
                {state.status === "error" && (
                  <p role="alert">
                    {state.message}{" "}
                    <button type="button" onClick={() => void load()}>
                      Erneut versuchen
                    </button>
                  </p>
                )}
                {state.message && state.status !== "error" && <p role="status">{state.message}</p>}
                {state.timeline && state.timeline.buckets.length === 0 && (
                  <p>Keine Fotos in dieser Auswahl.</p>
                )}
                <div className="library-timeline__years" aria-busy={state.status === "loading"}>
                  {years.groups.map(([year, buckets]) => (
                    <div
                      key={year}
                      className="library-timeline__year"
                      role="group"
                      aria-label={year}
                    >
                      <strong>{year}</strong>
                      <div>
                        {buckets.map((bucket) => (
                          <button
                            key={bucket.month}
                            type="button"
                            className="secondary-button"
                            disabled={state.status === "loading"}
                            aria-label={`${monthLabel(bucket.month!)}, ${countWithLabel(bucket.count, "Foto", "Fotos")}, ab hier anzeigen`}
                            onClick={() => void jump(bucket.month)}
                          >
                            {shortMonth(bucket.month!)}{" "}
                            <small>{bucket.count.toLocaleString("de-DE")}</small>
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                  {years.undated && (
                    <div className="library-timeline__year">
                      <button
                        type="button"
                        className="secondary-button"
                        disabled={state.status === "loading"}
                        onClick={() => void jump(years.undated!.month)}
                      >
                        Ohne Dateidatum <small>{years.undated.count.toLocaleString("de-DE")}</small>
                      </button>
                    </div>
                  )}
                </div>
              </div>
              <footer>
                <button type="button" className="secondary-button" onClick={() => setOpen(false)}>
                  Schließen
                </button>
              </footer>
            </DialogFrame>
          </div>,
          document.body,
        )}
    </>
  );
}
