import { useUiPreferences } from "../../hooks/useUiPreferences";
import type { FaceOverlayMode } from "./ImageGrid";
import { FaceVisibilityControl } from "./FaceVisibilityControl";

export function useFaceVisibility() {
  return useUiPreferences().values.photo_face_overlay_mode;
}

export function FaceVisibility() {
  const {
    values: { photo_face_overlay_mode: mode },
    previousFaceScope,
    setPreference,
  } = useUiPreferences();
  const scope = mode === "none" ? previousFaceScope : mode;
  const update = (value: FaceOverlayMode) => setPreference("photo_face_overlay_mode", value);
  return <FaceVisibilityControl mode={mode} scope={scope} onChange={update} />;
}
