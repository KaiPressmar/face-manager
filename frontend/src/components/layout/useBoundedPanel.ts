import { useLayoutEffect, type RefObject } from "react";
import { WORKSPACE_VIEWPORT_CHANGED, workspaceLayoutScale } from "../../utils/workspaceZoom";

const PANEL_MARGIN = 8;
const ANCHOR_GAP = 6;

export function useBoundedPanel(
  open: boolean,
  anchor: RefObject<HTMLElement>,
  panel: RefObject<HTMLElement>,
) {
  useLayoutEffect(() => {
    const trigger = anchor.current;
    const surface = panel.current;
    if (!open || !trigger || !surface) return;

    const position = () => {
      if (!trigger.getClientRects().length || !surface.getClientRects().length) {
        delete surface.dataset.floatingPlacement;
        return;
      }
      const scale = workspaceLayoutScale();
      const { right, top, bottom } = trigger.getBoundingClientRect();
      const bounds = surface.getBoundingClientRect();
      const width = window.innerWidth / scale;
      const height = window.innerHeight / scale;
      const below = height - bottom / scale - ANCHOR_GAP - PANEL_MARGIN;
      const above = top / scale - ANCHOR_GAP - PANEL_MARGIN;
      const requestedHeight = surface.scrollHeight + surface.offsetHeight - surface.clientHeight;
      const opensAbove = below < requestedHeight && above > below;
      const leftEdge = Math.max(
        PANEL_MARGIN,
        Math.min(right / scale - bounds.width / scale, width - PANEL_MARGIN - bounds.width / scale),
      );
      surface.style.setProperty("--floating-left", `${leftEdge}px`);
      surface.style.setProperty(
        "--floating-edge",
        `${opensAbove ? height - top / scale + ANCHOR_GAP : bottom / scale + ANCHOR_GAP}px`,
      );
      surface.style.setProperty("--floating-limit", `${Math.max(0, opensAbove ? above : below)}px`);
      surface.dataset.floatingPlacement = opensAbove ? "above" : "below";
    };

    position();
    const onScroll = (event: Event) => {
      if (!(event.target instanceof Node) || !surface.contains(event.target)) position();
    };
    const observer = new ResizeObserver(position);
    observer.observe(trigger);
    observer.observe(surface);
    window.addEventListener(WORKSPACE_VIEWPORT_CHANGED, position);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      observer.disconnect();
      window.removeEventListener(WORKSPACE_VIEWPORT_CHANGED, position);
      window.removeEventListener("scroll", onScroll, true);
      delete surface.dataset.floatingPlacement;
    };
  }, [open, anchor, panel]);
}
