import { useEffect, useState } from "react";

import { LIBRARY_BUSY_RETRY_EVENT, type LibraryBusyRetryDetail } from "../../utils/api";
import "./LibraryBusyNotice.css";

/**
 * Tells the user that a change is repeated automatically because the library
 * is briefly busy. Disappears as soon as the repeated change has finished.
 */
export default function LibraryBusyNotice() {
  const [retrying, setRetrying] = useState(0);
  useEffect(() => {
    const onRetry = (event: Event) => {
      const detail = (event as CustomEvent<LibraryBusyRetryDetail>).detail;
      setRetrying((count) =>
        detail?.settled
          ? Math.max(0, count - 1)
          : detail?.attempt === 1
            ? count + 1
            : Math.max(1, count),
      );
    };
    window.addEventListener(LIBRARY_BUSY_RETRY_EVENT, onRetry);
    return () => window.removeEventListener(LIBRARY_BUSY_RETRY_EVENT, onRetry);
  }, []);
  return (
    <div className="library-busy-notice" role="status" aria-live="polite">
      {retrying > 0 && (
        <span>
          <span className="library-busy-notice__pulse" aria-hidden="true" />
          Bibliothek ist kurz beschäftigt – wird wiederholt …
        </span>
      )}
    </div>
  );
}
