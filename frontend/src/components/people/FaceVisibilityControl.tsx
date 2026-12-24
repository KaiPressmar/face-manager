import ActionPopover from "../shared/ActionPopover";
import { OptionGroup } from "../shared/OptionGroup";
import type { FaceOverlayMode } from "./ImageGrid";
import "./FaceVisibility.css";

export const faceOptions = [
  { value: "all", label: "Alle Gesichter" },
  { value: "assigned", label: "Nur zugeordnete Gesichter" },
  { value: "none", label: "Keine Markierungen" },
] as const;

export function FaceVisibilityControl({
  mode,
  scope,
  onChange: update,
}: {
  mode: FaceOverlayMode;
  scope: Exclude<FaceOverlayMode, "none">;
  onChange: (value: FaceOverlayMode) => void;
}) {
  const shown = mode !== "none";
  const scopeLabel = faceOptions.find((option) => option.value === mode)?.label;
  return (
    <div className="face-visibility" role="group" aria-label="Gesichter im Foto">
      <button
        type="button"
        className="face-visibility__toggle"
        aria-pressed={shown}
        aria-label="Gesichtsmarkierungen"
        aria-description={scopeLabel}
        title={shown ? "Gesichtsmarkierungen ausblenden" : "Gesichtsmarkierungen einblenden"}
        onClick={() => update(shown ? "none" : scope)}
      >
        <svg
          aria-hidden="true"
          width="20"
          height="20"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M3 8V5a2 2 0 0 1 2-2h3m8 0h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3" />
          <path d="M8.5 9v1m7-1v1M9 14a4 4 0 0 0 6 0" />
          {mode === "assigned" ? (
            <path d="m15 19 2 2 5-5" />
          ) : (
            <path d="M21 16v3a2 2 0 0 1-2 2h-3" />
          )}
          {!shown && <path d="M2 2l20 20" />}
        </svg>
      </button>
      <ActionPopover label="Angezeigte Gesichter" triggerText="">
        <OptionGroup
          label="Gesichtsmarkierungen"
          value={mode}
          options={faceOptions}
          onChange={update}
        />
      </ActionPopover>
    </div>
  );
}
