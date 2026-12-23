import { fetchFaceActionHistory, replayFaceAction } from "./api";

/**
 * Undo a person change (rename, merge) that was just recorded in the change history.
 * Only the newest undoable step can be undone; once something else happened after it, this says so.
 */
export async function undoRecordedPersonChange(actionId: string): Promise<void> {
  const history = await fetchFaceActionHistory();
  const action = history.undo;
  if (!action || action.id !== actionId) {
    throw new Error(
      "Diese Änderung lässt sich nicht mehr rückgängig machen, weil danach etwas anderes geändert wurde. " +
        "Im Änderungsverlauf siehst du die letzten Schritte.",
    );
  }
  await replayFaceAction("undo", history, action);
}
