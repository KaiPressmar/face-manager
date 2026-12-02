import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useModalFocus } from "../../hooks/useModalFocus";
import "./ConfirmActionDialog.css";

interface Props {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  onConfirm: () => void | Promise<void>;
  onClose: () => void;
  returnFocusRef?: RefObject<HTMLElement>;
  errorMessage?: string;
}

export default function ConfirmActionDialog({ title, children, confirmLabel, onConfirm, onClose,
  returnFocusRef, errorMessage = "Die Aktion konnte nicht abgeschlossen werden." }: Props) {
  const id = useId();
  const dialog = useRef<HTMLElement>(null);
  const running = useRef(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  useModalFocus(dialog, onClose, !pending, true, undefined, undefined, returnFocusRef);

  async function confirmAction() {
    if (running.current) return;
    running.current = true;
    setError("");
    setPending(true);
    try {
      await onConfirm();
    } catch (failure) {
      setError(failure instanceof Error && failure.message ? failure.message : errorMessage);
      running.current = false;
      setPending(false);
      return;
    }
    onClose();
  }

  return createPortal(
    <div className="modal-backdrop confirm-action-backdrop" onMouseDown={(event) => {
      event.stopPropagation();
      if (event.target === event.currentTarget && !running.current) onClose();
    }} onClick={(event) => event.stopPropagation()}>
      <section ref={dialog} className="confirm-action-dialog" role="dialog" aria-modal="true"
        aria-labelledby={`${id}-title`} aria-describedby={`${id}-description`} aria-busy={pending}>
        <h2 id={`${id}-title`}>{title}</h2>
        <div id={`${id}-description`} className="confirm-action-dialog__description">{children}</div>
        {error && <p className="confirm-action-dialog__error" role="alert">{error}</p>}
        {pending && <p role="status">Aktion wird ausgeführt …</p>}
        <div className="confirm-action-dialog__actions">
          <button type="button" className="secondary-button" data-initial-focus disabled={pending} onClick={onClose}>Abbrechen</button>
          <button type="button" className="primary-button confirm-action-dialog__confirm" disabled={pending}
            onClick={() => void confirmAction()}>{confirmLabel}</button>
        </div>
      </section>
    </div>,
    document.body,
  );
}
