import type { ReactNode } from "react";

import type { ReviewStatusMessage } from "./reviewStatus";
import "./review-workflow.css";
import "./review-status-line.css";

interface Props {
  /** The message chosen with `pickReviewStatus`; nothing keeps the line empty but reserved. */
  message?: ReviewStatusMessage;
  /** Id of the message text, so a button elsewhere can point at what it undoes. */
  messageId: string;
  /** Buttons that belong to the message, for example its undo. */
  actions?: ReactNode;
}

/**
 * One reserved line under the review tabs for every notice of the page. It keeps its height whether
 * or not a message is shown, so a notice never moves the buttons or faces below it. Status messages
 * go to a polite live region that exists all the time; errors are alerts and stay until handled.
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
