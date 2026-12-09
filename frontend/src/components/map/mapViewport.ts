import { WORKSPACE_VIEWPORT_CHANGED, workspaceLayoutScale } from "../../utils/workspaceZoom";

export function mapViewportWidth() {
  return window.innerWidth / workspaceLayoutScale();
}

export function subscribeToMapViewport(listener: () => void) {
  window.addEventListener("resize", listener);
  window.addEventListener(WORKSPACE_VIEWPORT_CHANGED, listener);
  return () => {
    window.removeEventListener("resize", listener);
    window.removeEventListener(WORKSPACE_VIEWPORT_CHANGED, listener);
  };
}
