import { Icon } from "../shared/Icon";

export function ActivityDisclosure({
  label,
  count,
  expanded,
  controls,
  onToggle,
}: {
  label: string;
  count: number;
  expanded: boolean;
  controls: string;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      className="activity-disclosure"
      aria-expanded={expanded}
      aria-controls={controls}
      onClick={onToggle}
    >
      <Icon name="chevron" size={16} />
      {label}
      <span>{count.toLocaleString("de-DE")}</span>
    </button>
  );
}
