import { showActivity } from "./activityNavigation";
import { useOperationActivities } from "./operationActivity";

export default function OperationActivityLink({ activityId }: { activityId?: string }) {
  const activities = useOperationActivities();
  if (!activityId || !activities.some((activity) => activity.id === activityId)) return null;
  return (
    <button className="secondary-button" type="button" onClick={() => showActivity(activityId)}>
      In Aktivitäten ansehen
    </button>
  );
}
