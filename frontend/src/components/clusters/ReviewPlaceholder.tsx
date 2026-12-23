import type { GridSize } from "./PersonGridAppearance";
import "./review-placeholder.css";

interface Props {
  children: string;
  portraits?: boolean;
  size?: GridSize;
  toolbar?: boolean;
}

/** Mirror the incoming grid or list. Only the loading message enters the accessibility tree. */
export default function ReviewPlaceholder({ children, portraits, size, toolbar }: Props) {
  return (
    <div className="review-placeholder" role="status">
      <span className="review-placeholder__label">{children}</span>
      {toolbar && (
        <div className="review-placeholder__toolbar" aria-hidden="true">
          <span className="loading-placeholder" />
        </div>
      )}
      <div
        className={portraits ? "review-placeholder__portraits" : "review-placeholder__rows"}
        data-size={size}
        aria-hidden="true"
      >
        {Array.from({ length: portraits ? 6 : 3 }, (_, index) => (
          <div className="review-placeholder__item" key={index}>
            <span className="loading-placeholder" />
            <span className="loading-placeholder" />
          </div>
        ))}
      </div>
    </div>
  );
}
