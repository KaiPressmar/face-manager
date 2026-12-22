import { useEffect } from "react";
import { API_BASE } from "../utils/api";

const SEND_INTERVAL_MS = 2000;

export function usePhotoWorkInteraction(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    let lastSent = -Infinity;
    let timer: number | undefined;

    function send() {
      window.clearTimeout(timer);
      timer = undefined;
      lastSent = performance.now();
      void fetch(`${API_BASE}/photo-work/interaction`, { method: "POST", keepalive: true }).catch(
        () => {},
      );
    }

    function onInteraction(event: Event) {
      if (!event.isTrusted) return;
      const delay = SEND_INTERVAL_MS - (performance.now() - lastSent);
      if (delay <= 0) send();
      else if (timer === undefined) timer = window.setTimeout(send, delay);
    }

    function onVisibilityChange() {
      if (document.visibilityState === "visible") send();
    }

    const events = ["pointerdown", "pointermove", "keydown", "wheel"] as const;
    send();
    for (const event of events)
      window.addEventListener(event, onInteraction, { capture: true, passive: true });
    window.addEventListener("focus", send);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearTimeout(timer);
      for (const event of events) window.removeEventListener(event, onInteraction, true);
      window.removeEventListener("focus", send);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [enabled]);
}
