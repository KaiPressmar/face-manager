import { useLayoutEffect, type RefObject } from "react";

const margin = 12;
const gap = 14;
const padding = 4;

function visibleBounds(target: HTMLElement) {
  const rect = target.getBoundingClientRect();
  let left = Math.max(0, rect.left);
  let top = Math.max(0, rect.top);
  let right = Math.min(window.innerWidth, rect.right);
  let bottom = Math.min(window.innerHeight, rect.bottom);
  for (let parent = target.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
    const { overflowX, overflowY } = getComputedStyle(parent);
    if (overflowX === "visible" && overflowY === "visible") continue;
    const bounds = parent.getBoundingClientRect();
    if (overflowX !== "visible") {
      left = Math.max(left, bounds.left + parent.clientLeft);
      right = Math.min(right, bounds.left + parent.clientLeft + parent.clientWidth);
    }
    if (overflowY !== "visible") {
      top = Math.max(top, bounds.top + parent.clientTop);
      bottom = Math.min(bottom, bounds.top + parent.clientTop + parent.clientHeight);
    }
  }
  if (right <= left || bottom <= top) return null;
  return {
    left: Math.max(1, left - padding),
    top: Math.max(1, top - padding),
    right: Math.min(window.innerWidth - 1, right + padding),
    bottom: Math.min(window.innerHeight - 1, bottom + padding),
  };
}

function placeCard(card: HTMLElement, target: NonNullable<ReturnType<typeof visibleBounds>>) {
  const width = card.offsetWidth;
  const fullHeight = Math.min(card.scrollHeight + 2, window.innerHeight - 2 * margin);
  const centeredLeft = Math.max(margin, Math.min(window.innerWidth - margin - width, (target.left + target.right - width) / 2));
  const belowTop = target.bottom + gap;
  const below = window.innerHeight - margin - belowTop;
  const above = target.top - gap - margin;
  if (below >= fullHeight) return { left: centeredLeft, top: belowTop, maxHeight: below };
  if (above >= fullHeight) return { left: centeredLeft, top: target.top - gap - fullHeight, maxHeight: above };

  const sideTop = Math.max(margin, Math.min(window.innerHeight - margin - fullHeight, target.top));
  if (window.innerWidth - margin - target.right - gap >= width) {
    return { left: target.right + gap, top: sideTop, maxHeight: window.innerHeight - margin - sideTop };
  }
  if (target.left - gap - margin >= width) {
    return { left: target.left - gap - width, top: sideTop, maxHeight: window.innerHeight - margin - sideTop };
  }

  // On compact screens the card scrolls in the larger space beside the target.
  const maxHeight = Math.max(below, above);
  if (maxHeight < Math.min(160, fullHeight)) return null;
  return { left: centeredLeft, top: below >= above ? belowTop : margin, maxHeight };
}

export function useHelpSpotlight(
  layer: RefObject<HTMLDivElement>,
  card: RefObject<HTMLElement>,
  spotlight: RefObject<HTMLDivElement>,
  anchors: readonly string[],
  active: boolean,
) {
  useLayoutEffect(() => {
    if (!active) return;
    const shell = document.querySelector<HTMLElement>(".app-shell");
    const overlay = layer.current;
    const panel = card.current;
    const frame = spotlight.current;
    if (!shell || !overlay || !panel || !frame) return;

    let animation = 0;
    let target: HTMLElement | undefined;
    const resize = new ResizeObserver(schedule);

    function update() {
      if (!shell || !overlay || !panel || !frame) return;
      animation = 0;
      const candidates = anchors.flatMap((anchor) => Array.from(shell.querySelectorAll<HTMLElement>(`[data-help-anchor="${anchor}"]`)))
        .filter((element) => element.getClientRects().length > 0 && element.checkVisibility?.() !== false
          && getComputedStyle(element).visibility === "visible" && !element.closest('[hidden], [aria-hidden="true"]'));
      const next = candidates[0];
      if (target !== next) {
        if (target) resize.unobserve(target);
        if (next) {
          resize.observe(next);
          if (!visibleBounds(next)) next.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
        }
        target = next;
      }
      const match = candidates.find((candidate) => visibleBounds(candidate));
      const bounds = match && visibleBounds(match);
      const position = bounds && placeCard(panel, bounds);
      if (!match || !bounds || !position) {
        delete frame.dataset.anchor;
        return;
      }
      frame.dataset.anchor = match.dataset.helpAnchor;
      frame.style.left = `${bounds.left}px`;
      frame.style.top = `${bounds.top}px`;
      frame.style.width = `${bounds.right - bounds.left}px`;
      frame.style.height = `${bounds.bottom - bounds.top}px`;
      overlay.style.setProperty("--help-left", `${position.left}px`);
      overlay.style.setProperty("--help-top", `${position.top}px`);
      overlay.style.setProperty("--help-max-height", `${position.maxHeight}px`);
    }

    function schedule() {
      if (!animation) animation = window.requestAnimationFrame(update);
    }

    resize.observe(shell);
    resize.observe(panel);
    const mutations = new MutationObserver(schedule);
    mutations.observe(shell, { childList: true, subtree: true, attributes: true,
      attributeFilter: ["class", "style", "hidden", "open", "aria-hidden", "data-help-anchor"] });
    document.addEventListener("scroll", schedule, true);
    window.addEventListener("resize", schedule);
    update();
    return () => {
      window.cancelAnimationFrame(animation);
      window.removeEventListener("resize", schedule);
      document.removeEventListener("scroll", schedule, true);
      mutations.disconnect();
      resize.disconnect();
    };
  }, [active, anchors, card, layer, spotlight]);
}
