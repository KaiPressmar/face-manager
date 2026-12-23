import { useEffect, useState } from "react";
import { topNavigationDialog } from "../../utils/navigationOverlays";

const effects = ["sleigh", "comet", "hat", "glow"] as const;
type Effect = (typeof effects)[number];
const editing = 'input, textarea, select, [contenteditable="true"], [role="textbox"]';

// One shared clock for the entire frame. No navigation or scroll state is recorded.
export function useWinterSurprises(enabled: boolean) {
  const [effect, setEffect] = useState<Effect>();
  useEffect(() => {
    if (!enabled) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)");
    let next = 0;
    let previous: Effect | undefined;
    let finish: number;
    let idle: number;

    const clear = () => {
      window.clearTimeout(finish);
      setEffect(undefined);
    };
    const surprise = (event?: Event) => {
      const now = performance.now();
      if (now < next || document.hidden || reduced.matches) return;
      if (
        event instanceof KeyboardEvent &&
        (event.repeat ||
          !["Tab", "Enter", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key))
      )
        return;
      if (
        event?.target instanceof Element &&
        event.target.closest(editing + ", .winter-scene, .holiday-settings__actions")
      )
        return;
      if (document.activeElement?.matches(editing) || topNavigationDialog()) return;
      const available = effects.filter((value) => value !== previous);
      previous = previous ? available[Math.floor(Math.random() * available.length)] : "sleigh";
      next = now + 16000 + Math.random() * 22000;
      setEffect(previous);
      finish = window.setTimeout(clear, 6400);
      window.clearTimeout(idle);
      idle = window.setTimeout(surprise, 45000 + Math.random() * 40000);
    };
    // A first visit also gets a fly-by if the user simply watches the preview.
    idle = window.setTimeout(surprise, 2200);
    const cancelOnEdit = () => {
      if (document.activeElement?.matches(editing) || topNavigationDialog()) clear();
    };
    document.addEventListener("click", surprise);
    document.addEventListener("keydown", surprise);
    document.addEventListener("scroll", surprise, true);
    document.addEventListener("focusin", cancelOnEdit);
    document.addEventListener("visibilitychange", clear);
    reduced.addEventListener("change", clear);
    return () => {
      document.removeEventListener("click", surprise);
      document.removeEventListener("keydown", surprise);
      document.removeEventListener("scroll", surprise, true);
      document.removeEventListener("focusin", cancelOnEdit);
      document.removeEventListener("visibilitychange", clear);
      reduced.removeEventListener("change", clear);
      window.clearTimeout(idle);
      clear();
    };
  }, [enabled]);
  return enabled ? effect : undefined;
}
