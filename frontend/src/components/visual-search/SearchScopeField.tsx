import { useId } from "react";

export type SearchScopeChoice = "" | "scope" | "library";

export default function SearchScopeField({
  label,
  omitted,
  value,
  disabled,
  onChange,
}: {
  label?: string;
  omitted?: readonly string[];
  value: SearchScopeChoice;
  disabled?: boolean;
  onChange: (choice: SearchScopeChoice) => void;
}) {
  const selectionId = useId();
  const noticeId = useId();
  if (!label && !omitted?.length) return <p>Suchbereich: ganze Bibliothek</p>;
  return (
    <div className="visual-search-dialog__scope">
      <label htmlFor={selectionId}>Suchbereich</label>
      <select
        id={selectionId}
        value={value}
        disabled={disabled}
        aria-describedby={omitted?.length ? noticeId : undefined}
        onChange={(event) => onChange(event.currentTarget.value as SearchScopeChoice)}
      >
        {omitted?.length ? <option value="">Suchbereich bewusst wählen</option> : null}
        {label ? <option value="scope">{label}</option> : null}
        <option value="library">Ganze Bibliothek</option>
      </select>
      {omitted?.length ? (
        <p id={noticeId}>Nicht anwendbare Filter der Bilderansicht: {omitted.join(", ")}.</p>
      ) : null}
    </div>
  );
}
