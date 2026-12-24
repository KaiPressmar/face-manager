import { useId, useRef, type ReactNode, type RefObject } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";

interface Props {
  title: string;
  className: string;
  onClose: () => void;
  busy?: boolean;
  describedBy?: string;
  /** Let a child control handle Escape before the surrounding dialog. */
  deferEscape?: (target: EventTarget | null) => boolean;
  returnFocusRef?: RefObject<HTMLElement>;
  headerActions?: ReactNode;
  children: ReactNode;
}

/** Shared modal semantics and keyboard behavior. Backdrop and actions belong to the caller. */
export default function DialogFrame({
  title,
  className,
  onClose,
  busy = false,
  describedBy,
  deferEscape,
  returnFocusRef,
  headerActions,
  children,
}: Props) {
  const titleId = useId();
  const dialog = useRef<HTMLElement>(null);
  useModalFocus(dialog, onClose, !busy, true, deferEscape, undefined, returnFocusRef);
  const heading = <h2 id={titleId}>{title}</h2>;
  return (
    <section
      ref={dialog}
      className={className}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={describedBy}
      aria-busy={busy || undefined}
    >
      {headerActions ? (
        <header>
          {heading}
          {headerActions}
        </header>
      ) : (
        heading
      )}
      {children}
    </section>
  );
}
