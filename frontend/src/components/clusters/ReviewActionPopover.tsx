import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useBoundedPanel } from "../layout/useBoundedPanel";
import "./review-action-popover.css";

export default function ReviewActionPopover({
  label,
  triggerText,
  children,
  keepMounted = false,
  closeOnAction = true,
}: {
  label: string;
  triggerText?: string;
  children: ReactNode;
  keepMounted?: boolean;
  closeOnAction?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const anchor = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  useBoundedPanel(open, anchor, panel);

  useEffect(() => {
    if (!open) return;
    const firstControl = panel.current?.querySelector<HTMLElement>(
      "button:not(:disabled), select:not(:disabled), input:not(:disabled)",
    );
    (firstControl ?? panel.current)?.focus({ preventScroll: true });
    const dismissOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismissOutside);
    return () => document.removeEventListener("pointerdown", dismissOutside);
  }, [open]);

  const close = () => {
    setOpen(false);
    anchor.current?.focus({ preventScroll: true });
  };

  return (
    <div
      ref={root}
      className="review-action-popover"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !open) return;
        event.preventDefault();
        event.stopPropagation();
        close();
      }}
    >
      <button
        ref={anchor}
        type="button"
        className="secondary-button"
        aria-label={triggerText ? label : undefined}
        title={triggerText ? label : undefined}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
      >
        {triggerText ?? label}
      </button>
      {(open || keepMounted) && (
        <div
          ref={panel}
          id={id}
          className="review-action-popover__panel"
          role="group"
          aria-label={label}
          hidden={!open}
          tabIndex={-1}
          onClick={(event) => {
            if (
              closeOnAction &&
              event.target instanceof Element &&
              event.currentTarget.contains(event.target) &&
              event.target.closest("button:not(:disabled)")
            )
              close();
          }}
        >
          {children}
        </div>
      )}
    </div>
  );
}
