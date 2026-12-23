import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";
import {
  registerNavigationDialog,
  topNavigationDialog as activeModal,
} from "../utils/navigationOverlays";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), details > summary:first-of-type, [tabindex]:not([tabindex="-1"])';

const isVisible = (element: HTMLElement) =>
  element.getClientRects().length > 0 &&
  getComputedStyle(element).visibility === "visible" &&
  !element.closest('[inert], [aria-hidden="true"]');

const canFocus = (element: HTMLElement) => isVisible(element) && !element.matches(":disabled");

function tabStops(dialog: HTMLElement) {
  return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => canFocus(element) && element.tabIndex >= 0,
  );
}

function focusDialog(dialog: HTMLElement, preventScroll = false) {
  if (!dialog.hasAttribute("tabindex")) dialog.tabIndex = -1;
  const preferred = dialog.querySelector<HTMLElement>("[data-initial-focus], [autofocus]");
  const target = preferred && canFocus(preferred) ? preferred : (tabStops(dialog)[0] ?? dialog);
  target.focus({ preventScroll });
}

/** Keep keyboard focus inside an open dialog and return it to its opener. */
export function useModalFocus(
  dialogRef: RefObject<HTMLElement>,
  onClose: () => void,
  canClose = true,
  active = true,
  deferEscape?: (target: EventTarget | null) => boolean,
  dismissInnerLayer?: () => boolean,
  returnFocusRef?: RefObject<HTMLElement>,
) {
  const onCloseRef = useRef(onClose);
  const canCloseRef = useRef(canClose);
  const deferEscapeRef = useRef(deferEscape);
  const dismissInnerLayerRef = useRef(dismissInnerLayer);
  const openerRef = useRef<HTMLElement | null>(null);
  const presentedDialogRef = useRef<HTMLElement | null>(null);
  const wasActiveRef = useRef(false);
  if (active && !wasActiveRef.current) {
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
  }
  wasActiveRef.current = active;
  onCloseRef.current = onClose;
  canCloseRef.current = canClose;
  deferEscapeRef.current = deferEscape;
  dismissInnerLayerRef.current = dismissInnerLayer;

  useEffect(() => {
    if (!active) return;
    const dismiss = () => {
      if (canCloseRef.current && !dismissInnerLayerRef.current?.()) onCloseRef.current();
    };
    const unregister = registerNavigationDialog(dialogRef, dismiss);
    // A page can request a dialog before its async data has arrived. Read the
    // live ref for every event rather than capturing a missing or replaced node.
    const onKeyDown = (event: KeyboardEvent) => {
      const dialog = dialogRef.current;
      if (!dialog) return;
      if (activeModal() !== dialog) return;
      if (event.key === "Escape") {
        if (event.defaultPrevented || event.isComposing) return;
        // A filled search or open menu inside the topmost dialog handles its own Escape.
        const layer =
          event.target instanceof Element ? event.target.closest("[data-escape-layer]") : null;
        if (layer && dialog.contains(layer)) return;
        if (CSS.supports("selector(select:open)") && dialog.querySelector("select:open")) return;
        if (deferEscapeRef.current?.(event.target)) return;
        event.preventDefault();
        event.stopPropagation();
        dismiss();
      } else if (event.key === "Tab") {
        const items = tabStops(dialog);
        if (items.length === 0) {
          event.preventDefault();
          dialog.focus();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        if (!dialog.contains(document.activeElement)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (
          event.shiftKey &&
          (document.activeElement === first || document.activeElement === dialog)
        ) {
          event.preventDefault();
          last.focus();
        } else if (
          !event.shiftKey &&
          (document.activeElement === last || document.activeElement === dialog)
        ) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    const onFocusIn = (event: FocusEvent) => {
      const dialog = dialogRef.current;
      if (dialog && activeModal() === dialog && !dialog.contains(event.target as Node))
        focusDialog(dialog);
    };
    document.addEventListener("keydown", onKeyDown, true);
    document.addEventListener("focusin", onFocusIn, true);
    return () => {
      unregister();
      document.removeEventListener("keydown", onKeyDown, true);
      document.removeEventListener("focusin", onFocusIn, true);
      const opener = openerRef.current;
      const fallback = returnFocusRef?.current;
      const target = opener?.isConnected && canFocus(opener) ? opener : fallback;
      if (target?.isConnected && canFocus(target)) target.focus({ preventScroll: true });
    };
  }, [dialogRef, active, returnFocusRef]);

  // Run after each render to cover a delayed dialog mount as well as focus
  // lost when a save temporarily disables the focused input.
  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!active || !dialog) {
      presentedDialogRef.current = null;
      return;
    }
    if (activeModal() !== dialog) return;
    const preserveScroll = presentedDialogRef.current === dialog;
    presentedDialogRef.current = dialog;
    const focused = document.activeElement;
    if (focused && dialog.contains(focused) && !focused.matches(":disabled")) return;
    focusDialog(dialog, preserveScroll);
  });
}
