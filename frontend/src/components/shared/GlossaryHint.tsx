import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { REVIEW_TERMS, type ExplainedTermKey } from "./reviewTerms";
import "./glossary-hint.css";

/** Space (px) kept between the explanation and the window edge. */
const EDGE = 8;

/**
 * „?“ button that explains one term of `REVIEW_TERMS` in a sentence (#321). A disclosure, not a hover
 * tooltip: click, Enter or Space opens it, Esc, a second click or a click elsewhere closes it, and the
 * open explanation also describes the button for screen readers.
 */
export default function GlossaryHint({
  term,
  className,
}: {
  term: ExplainedTermKey;
  className?: string;
}) {
  const { label, explanation } = REVIEW_TERMS[term];
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLSpanElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLSpanElement>(null);
  const panelId = useId();

  // Keep the explanation inside the window, even next to the edge, at 320 px or at high zoom.
  useLayoutEffect(() => {
    if (!open) return;
    const panel = panelRef.current;
    if (!panel) return;
    const place = () => {
      panel.style.setProperty("--glossary-shift", "0px");
      const rect = panel.getBoundingClientRect();
      const width = document.documentElement.clientWidth;
      const next =
        rect.left < EDGE
          ? EDGE - rect.left
          : rect.right > width - EDGE
            ? width - EDGE - rect.right
            : 0;
      panel.style.setProperty("--glossary-shift", `${next}px`);
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent | FocusEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("focusin", close);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("focusin", close);
    };
  }, [open]);

  return (
    <span
      ref={rootRef}
      className={className ? `glossary-hint ${className}` : "glossary-hint"}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !open) return;
        // Esc closes only the explanation, not a dialog or menu around it.
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        buttonRef.current?.focus();
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        className="glossary-hint__button"
        aria-label={`Was bedeutet „${label}“?`}
        aria-expanded={open}
        aria-controls={panelId}
        aria-describedby={open ? panelId : undefined}
        onClick={(event) => {
          // A hint inside a clickable card header must not trigger the header as well.
          event.stopPropagation();
          setOpen((value) => !value);
        }}
      >
        ?
      </button>
      <span ref={panelRef} id={panelId} className="glossary-hint__panel" hidden={!open}>
        <strong>{label}:</strong> {explanation}
      </span>
    </span>
  );
}
