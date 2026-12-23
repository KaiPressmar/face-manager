export const IMAGE_PATH_CLEANUP_ACTIVITY_ID = "library:path-cleanup";
export const SHOW_ACTIVITY_EVENT = "face-manager:show-activity";

export function showActivity(taskId: string) {
  window.requestAnimationFrame(() => {
    window.dispatchEvent(new CustomEvent(SHOW_ACTIVITY_EVENT, { detail: taskId }));
  });
}
