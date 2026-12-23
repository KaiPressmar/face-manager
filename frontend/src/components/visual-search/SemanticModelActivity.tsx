import LoadingStatus from "../shared/LoadingStatus";
import { semanticModelProgress } from "./semanticModelProgress";
import type { ModelActivity } from "./useSemanticSearchStatus";

export default function SemanticModelActivity({ activity }: { activity?: ModelActivity }) {
  if (!activity) return null;
  if (activity.state === "running") {
    const { text, percent } = semanticModelProgress(activity);
    return percent === undefined ? (
      <LoadingStatus>{text}</LoadingStatus>
    ) : (
      <div>
        <p>{text}</p>
        <progress aria-label="Übertragung des Modellpakets" max={100} value={percent} />
      </div>
    );
  }
  if (activity.state === "failed") return null;
  return <p role="status">Suchmodell installiert.</p>;
}
