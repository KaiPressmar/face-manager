import "./ModeSwitch.css";
import type { Ref } from "react";

interface Mode<T extends string> {
  value: T;
  label: string;
  controls?: string;
  anchor?: string;
  description?: string;
  ref?: Ref<HTMLButtonElement>;
}

/** Short mutually exclusive views of the same workspace. Each control remains tabbable. */
export function ModeSwitch<T extends string>({
  label,
  value,
  options,
  onChange,
  className = "",
}: {
  label: string;
  value: T;
  options: readonly Mode<T>[];
  onChange: (value: T) => void;
  className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={`mode-switch ${className}`}>
      {options.map((option) => (
        <button
          type="button"
          ref={option.ref}
          key={option.value}
          data-help-anchor={option.anchor}
          aria-controls={option.controls}
          aria-description={option.description}
          title={option.description}
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
