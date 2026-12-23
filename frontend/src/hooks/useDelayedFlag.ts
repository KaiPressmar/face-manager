import { useEffect, useState } from "react";

/**
 * True once `flag` has been true for `delayMs` without a break. Turns false at once when the flag does.
 * Lets a short wait stay quiet and a long one explain itself.
 */
export function useDelayedFlag(flag: boolean, delayMs = 2000): boolean {
  const [delayed, setDelayed] = useState(false);
  useEffect(() => {
    if (!flag) {
      setDelayed(false);
      return;
    }
    const timer = window.setTimeout(() => setDelayed(true), delayMs);
    return () => window.clearTimeout(timer);
  }, [delayMs, flag]);
  return flag && delayed;
}
