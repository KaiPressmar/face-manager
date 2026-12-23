import { createPortal } from "react-dom";
import type { ComponentProps } from "react";
import DialogFrame from "../shared/DialogFrame";
import PersonAssignment from "./PersonAssignment";

type Props = ComponentProps<typeof PersonAssignment> & {
  onClose: () => void;
  error?: string;
  overGallery?: boolean;
};

/** Keeps the photo or group visible while choosing a person. */
export default function PersonAssignmentDialog({
  onClose,
  error,
  overGallery,
  ...assignment
}: Props) {
  return createPortal(
    <div
      className={overGallery ? "modal-backdrop gallery-face-assignment-backdrop" : "modal-backdrop"}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !assignment.busy) onClose();
      }}
    >
      <DialogFrame
        title="Person zuweisen"
        className="review-person-picker"
        busy={assignment.busy}
        onClose={onClose}
      >
        <PersonAssignment {...assignment} onCancel={onClose} />
        {error && <p role="alert">{error}</p>}
      </DialogFrame>
    </div>,
    document.body,
  );
}
