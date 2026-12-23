import { useCallback, useEffect, useRef } from "react";

function scrollParent(element: HTMLElement): HTMLElement | null {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const overflow = getComputedStyle(node).overflowY;
    if (overflow === "auto" || overflow === "scroll") return node;
  }
  return null;
}

/**
 * Calls `onLoadMore` whenever the returned sentinel gets close to the visible area.
 * Pass `enabled=false` while a page is loading, after an error, or when nothing is left:
 * the observer is disconnected then, so a failing request cannot loop. It is created
 * again once `enabled` returns, which also loads the next page if the sentinel is still in view.
 */
export function useAutoLoadMore(enabled: boolean, onLoadMore: () => void) {
  const sentinel = useRef<HTMLElement | null>(null);
  const callback = useRef(onLoadMore);
  callback.current = onLoadMore;
  const ref = useCallback((element: HTMLElement | null) => {
    sentinel.current = element;
  }, []);
  useEffect(() => {
    const element = sentinel.current;
    if (!enabled || !element || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          observer.disconnect();
          callback.current();
        }
      },
      { root: scrollParent(element), rootMargin: "600px 0px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [enabled]);
  return ref;
}
