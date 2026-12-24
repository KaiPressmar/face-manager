import { focusMenuEntry, moveMenuFocus, openWithArrow, type MenuEntry } from "./menuKeyboard";
import { Icon, type IconName } from "./Icon";
import { useEffect, useLayoutEffect, useId, useRef, useState, type ReactNode } from "react";
import { useBoundedPanel } from "../layout/useBoundedPanel";
import "./ActionPopover.css";

export default function ActionPopover({
  label,
  triggerText,
  icon,
  children,
  keepMounted = false,
  closeOnAction = true,
}: {
  label: string;
  triggerText?: string;
  icon?: IconName;
  children: ReactNode;
  keepMounted?: boolean;
  closeOnAction?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const entry = useRef<MenuEntry>("selected");
  const root = useRef<HTMLDivElement>(null);
  const anchor = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  useBoundedPanel(open, anchor, panel);

  useLayoutEffect(() => {
    if (open) focusMenuEntry(panel.current, entry.current);
  }, [open]);

  useEffect(() => {
    if (!open) return;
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
      data-escape-layer={open ? "" : undefined}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (
          event.key !== "Escape" ||
          !open ||
          event.defaultPrevented ||
          event.nativeEvent.isComposing
        )
          return;
        if (CSS.supports("selector(select:open)") && panel.current?.querySelector("select:open"))
          return;
        event.preventDefault();
        event.stopPropagation();
        close();
      }}
    >
      <button
        ref={anchor}
        type="button"
        className="secondary-button"
        aria-label={triggerText !== undefined || icon ? label : undefined}
        title={label + " · ↓ öffnen, Esc schließen"}
        aria-keyshortcuts="ArrowDown ArrowUp"
        onKeyDown={(event) =>
          openWithArrow(event, (edge) => {
            entry.current = edge;
            if (open) focusMenuEntry(panel.current, edge);
            else setOpen(true);
          })
        }
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          entry.current = "selected";
          setOpen(!open);
        }}
      >
        {icon ? (
          <>
            <Icon name={icon} />
            <span>{label}</span>
          </>
        ) : triggerText === "…" ? (
          <Icon name="more" />
        ) : (
          <>
            {triggerText ?? label}
            <Icon name="chevron" size={16} />
          </>
        )}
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
          onKeyDown={(event) => moveMenuFocus(event)}
          onClick={(event) => {
            if (
              closeOnAction &&
              !event.defaultPrevented &&
              event.target instanceof Element &&
              event.currentTarget.contains(event.target) &&
              !event.target.closest("[data-keep-popover]") &&
              event.target.closest("button:enabled, a[href]")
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
