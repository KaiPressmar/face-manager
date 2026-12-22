import type { ReactNode } from "react";

import type { ReviewStatusMessage } from "./reviewStatus";
import "./review-workflow.css";
import "./review-status-line.css";

interface Props {
  /** The message chosen with `pickReviewStatus`; an empty live region does not reserve space. */
  message?: ReviewStatusMessage;
  /** Id of the message text, so a button elsewhere can point at what it undoes. */
  messageId: string;
  /** Buttons that belong to the message, for example its undo. */
  actions?: ReactNode;
}

/**
 * One live region for review notices, present even while visually empty. Errors are alerts and stay
 * until handled. The review workspace places shown messages away from the face grid where possible.
 */
export default function ReviewStatusLine({ message, messageId, actions }: Props) {
  const error = message?.kind === "error";
  return (
    <div
      className={message ? "review-status-line review-workflow-feedback" : "review-status-line"}
      data-kind={message?.kind}
    >
      <span id={error ? undefined : messageId} role="status" className="review-status-line__text">
        {!error && message?.text}
      </span>
      {error && (
        <span id={messageId} role="alert" className="review-status-line__text">
          {message.text}
        </span>
      )}
      {message && actions}
    </div>
  );
}
