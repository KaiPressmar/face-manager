import { ActionButton } from "../shared/ActionButton";
import { useEffect, useState, type CSSProperties } from "react";
import { useTheme } from "../../theme/ThemeContext";
import { ACCENT_PRESETS, readAccent } from "../../utils/accentColor";
import { accentVariables } from "../../utils/theme";
import "./accent-settings.css";

const standardAccent = "#006761";
const standard = { label: "Standard", value: null };
const options = [standard, ...ACCENT_PRESETS];

export default function AccentSettings() {
  const { accent, setAccent } = useTheme();
  const custom = accent !== null && !ACCENT_PRESETS.some(({ value }) => value === accent);
  const [editing, setEditing] = useState(custom);
  const [draft, setDraft] = useState(accent ?? standardAccent);
  const validDraft = readAccent(draft);
  const showCustom = editing || custom;
  const previewAccent = showCustom && validDraft ? validDraft : accent;
  const previewStyle = accentVariables(previewAccent) as CSSProperties;

  useEffect(() => {
    setEditing(false);
    setDraft(accent ?? standardAccent);
  }, [accent]);

  return (
    <>
      <fieldset className="settings-accent">
        <legend>Akzentfarbe</legend>
        <div className="settings-accent__choices">
          {options.map(({ label, value }) => (
            <label key={label} className="settings-accent__choice">
              <input
                type="radio"
                name="settings-accent"
                checked={!showCustom && accent === value}
                onChange={() => {
                  setEditing(false);
                  setAccent(value);
                }}
              />
              <span
                className="settings-accent__swatch"
                style={{ backgroundColor: value ?? standardAccent }}
                aria-hidden="true"
              />
              <span>{label}</span>
            </label>
          ))}
          <label className="settings-accent__choice">
            <input
              type="radio"
              name="settings-accent"
              checked={showCustom}
              onChange={() => setEditing(true)}
            />
            Eigene Farbe
          </label>
        </div>
        {showCustom && (
          <div className="settings-accent__custom">
            <label>
              Farbwähler{" "}
              <input
                type="color"
                value={validDraft ?? accent ?? standardAccent}
                onChange={(event) => {
                  setDraft(event.currentTarget.value);
                }}
              />
            </label>
            <label>
              Hex-Wert{" "}
              <input
                type="text"
                value={draft}
                maxLength={7}
                autoComplete="off"
                spellCheck={false}
                placeholder="#RRGGBB"
                aria-invalid={!validDraft}
                onChange={(event) => setDraft(event.currentTarget.value)}
              />
            </label>
            <ActionButton
              disabled={!validDraft || validDraft === accent}
              onClick={() => validDraft && setAccent(validDraft)}
            >
              Farbe übernehmen
            </ActionButton>
            {!validDraft && (
              <p className="settings-feedback settings-feedback--error" role="status">
                Gib die Farbe im Format #RRGGBB an.
              </p>
            )}
          </div>
        )}
        <div
          className="settings-accent-preview"
          role="group"
          aria-label="Vorschau der Akzentfarbe"
          style={previewStyle}
        >
          <span className="settings-accent-preview__action">Aktion</span>
          <span className="settings-accent-preview__selected">Ausgewählt</span>
          <span className="settings-accent-preview__focus">Tastaturfokus</span>
        </div>
        {accent && (
          <button
            className="secondary-button"
            type="button"
            onClick={() => {
              setEditing(false);
              setAccent(null);
            }}
          >
            Akzent zurücksetzen
          </button>
        )}
      </fieldset>
    </>
  );
}
