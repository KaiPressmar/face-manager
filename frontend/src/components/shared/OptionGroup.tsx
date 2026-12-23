import { useState } from "react";
import { Icon } from "./Icon";
import { moveMenuFocus } from "./menuKeyboard";
import "./OptionGroup.css";

interface Props<T extends string> {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
}

/** One visible choice per row. The enclosing surface decides when to dismiss. */
export function OptionGroup<T extends string>({ label, value, options, onChange }: Props<T>) {
  const [focused, setFocused] = useState<T>();
  const stop = options.some((option) => option.value === (focused ?? value))
    ? (focused ?? value)
    : options[0]?.value;
  return (
    <div
      role="group"
      aria-label={label}
      className="option-group"
      aria-description="Mit den Pfeiltasten auf und ab wechseln, mit Eingabe auswählen. Tab springt zur nächsten Steuerung."
      onKeyDown={(event) => moveMenuFocus(event)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setFocused(undefined);
      }}
    >
      <span className="option-group__label">{label}</span>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className="option-group__choice"
          tabIndex={option.value === stop ? 0 : -1}
          onFocus={() => setFocused(option.value)}
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
        >
          <span>{option.label}</span>
          {value === option.value && <Icon name="check" size={16} />}
        </button>
      ))}
    </div>
  );
}
