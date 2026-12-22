import { useId } from "react";
import "./review-person-filters.css";

export type PersonSort = "default" | "asc" | "desc";

export default function ReviewPersonSort({
  value,
  disabled,
  onChange,
}: {
  value: PersonSort;
  disabled?: boolean;
  onChange: (value: PersonSort) => void;
}) {
  const labelId = useId();
  return (
    <label className="review-person-filters__field">
      <span id={labelId}>Sortierung</span>
      <select
        aria-labelledby={labelId}
        value={value}
        disabled={disabled}
        onChange={(event) => {
          const order = event.currentTarget.value;
          onChange(order === "asc" || order === "desc" ? order : "default");
        }}
      >
        <option value="default">Standard</option>
        <option value="asc">Personen A–Z</option>
        <option value="desc">Personen Z–A</option>
      </select>
    </label>
  );
}
