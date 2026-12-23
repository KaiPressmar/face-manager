import type { ReactNode } from "react";
import ActionPopover from "../shared/ActionPopover";
import { OptionGroup } from "../shared/OptionGroup";
import "./person-list-tools.css";

const sizes = [
  { value: "small", label: "Kompakt" },
  { value: "standard", label: "Standard" },
  { value: "large", label: "Groß" },
] as const;
export type GridSize = (typeof sizes)[number]["value"];

interface AppearanceProps {
  label: "Porträtgröße" | "Fotogröße" | "Vorschaugröße";
  value: GridSize;
  onChange: (size: GridSize) => void;
}

export default function PersonGridAppearance({ label, value, onChange }: AppearanceProps) {
  return (
    <ActionPopover label="Ansicht" icon="grid">
      <OptionGroup label={label} value={value} options={sizes} onChange={onChange} />
    </ActionPopover>
  );
}

interface ListToolsProps<T extends string> {
  children: ReactNode;
  sort: T;
  options: readonly { value: T; label: string }[];
  onSort: (value: T) => void;
  size?: AppearanceProps;
  actions?: ReactNode;
  disabled?: boolean;
}

/** Keep search, ordering and density in one predictable row in both lists. */
export function PersonListTools<T extends string>({
  children,
  sort,
  options,
  onSort,
  size,
  actions,
  disabled,
}: ListToolsProps<T>) {
  return (
    <div className="person-list-tools">
      {children}
      <div className="person-list-tools__display">
        <ActionPopover label="Sortierung" icon="sort">
          <fieldset className="person-list-tools__order" disabled={disabled}>
            <OptionGroup label="Sortieren nach" value={sort} options={options} onChange={onSort} />
          </fieldset>
        </ActionPopover>
        {size && <PersonGridAppearance {...size} />}
        {actions}
      </div>
    </div>
  );
}
