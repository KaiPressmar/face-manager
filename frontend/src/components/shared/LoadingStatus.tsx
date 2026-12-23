import type { ReactNode } from "react";
import { useDelayedFlag } from "../../hooks/useDelayedFlag";
import "./LoadingStatus.css";

export default function LoadingStatus({ children }: { children: ReactNode }) {
  const animate = useDelayedFlag(true, 180);
  return (
    <p className="loading-status" role="status">
      <span
        className="loading-status__indicator"
        aria-hidden="true"
        data-animate={animate || undefined}
      />
      {children}
    </p>
  );
}
