import { type RefObject, useEffect, useRef, useState } from "react";

const VIEW_DWELL_MS = 400;
const MIN_VISIBLE_RATIO = 0.5;

/** Seeing a tile's placeholder, or a preview behind the sticky controls, does not count. */
function isPreviewVisible(image: HTMLImageElement) {
  if (!image.isConnected || !image.complete || !image.naturalWidth || document.hidden) return false;
  const { left, top, width, height } = image.getBoundingClientRect();
  return document.elementFromPoint(left + width / 2, top + height / 2) === image;
}

/** Observes loaded previews separately from the group observer that prefetches them. */
export function useViewedFacePreviews(rootRef: RefObject<HTMLDivElement>, shown: boolean) {
  const [viewed, setViewed] = useState<ReadonlySet<number>>(() => new Set());
  const viewedRef = useRef(viewed);

  useEffect(() => {
    const root = rootRef.current;
    if (!shown || !root || typeof IntersectionObserver === "undefined") return;
    const intersecting = new Map<HTMLImageElement, number>();
    const timers = new Map<HTMLImageElement, number>();
    let frame = 0;

    const updateDwell = () => {
      frame = 0;
      for (const [image, id] of intersecting) {
        if (!isPreviewVisible(image)) {
          window.clearTimeout(timers.get(image));
          timers.delete(image);
        } else if (!timers.has(image)) {
          timers.set(
            image,
            window.setTimeout(() => {
              timers.delete(image);
              if (!intersecting.has(image) || !isPreviewVisible(image)) return;
              observer.unobserve(image);
              intersecting.delete(image);
              if (viewedRef.current.has(id)) return;
              viewedRef.current = new Set(viewedRef.current).add(id);
              setViewed(viewedRef.current);
            }, VIEW_DWELL_MS),
          );
        }
      }
    };
    const scheduleDwell = () => {
      if (!frame && intersecting.size) frame = window.requestAnimationFrame(updateDwell);
    };
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const image = entry.target as HTMLImageElement;
          if (entry.isIntersecting && entry.intersectionRatio >= MIN_VISIBLE_RATIO) {
            intersecting.set(image, Number(image.parentElement?.dataset.batchFace));
          } else {
            intersecting.delete(image);
            window.clearTimeout(timers.get(image));
            timers.delete(image);
            if (!image.isConnected) observer.unobserve(image);
          }
        }
        scheduleDwell();
      },
      { threshold: MIN_VISIBLE_RATIO },
    );
    const observeLoaded = (image: EventTarget | null) => {
      if (!(image instanceof HTMLImageElement) || !image.complete || !image.naturalWidth) return;
      const id = Number(image.parentElement?.dataset.batchFace);
      if (Number.isSafeInteger(id) && id > 0 && !viewedRef.current.has(id)) observer.observe(image);
    };
    const onLoad = (event: Event) => observeLoaded(event.target);
    const onVisibilityChange = () => {
      if (document.hidden) {
        timers.forEach((timer) => window.clearTimeout(timer));
        timers.clear();
      } else {
        scheduleDwell();
      }
    };
    root.addEventListener("load", onLoad, true);
    root.querySelectorAll<HTMLImageElement>("[data-batch-face] img").forEach(observeLoaded);
    // The sticky footer can cover a tile without changing its intersection.
    document.addEventListener("scroll", scheduleDwell, { capture: true, passive: true });
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("resize", scheduleDwell);
    return () => {
      root.removeEventListener("load", onLoad, true);
      document.removeEventListener("scroll", scheduleDwell, true);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("resize", scheduleDwell);
      observer.disconnect();
      window.cancelAnimationFrame(frame);
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, [rootRef, shown]);

  return viewed;
}
