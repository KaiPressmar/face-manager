import { useId, useState } from "react";
import PersonCombobox, { isExactMatch, personKey, type PersonOption } from "./PersonCombobox";

export type { PersonOption } from "./PersonCombobox";

interface Props {
  people: PersonOption[];
  peopleStatus: "idle" | "loading" | "ready" | "error";
  busy: boolean;
  faceCount: number;
  wholeGroup: boolean;
  currentPersonName?: string;
  explicitScope?: boolean;
  onRetry: () => void;
  onAssign: (name: string) => void;
}

export default function PersonAssignment({
  people, peopleStatus, busy, faceCount, wholeGroup, currentPersonName, explicitScope, onRetry, onAssign,
}: Props) {
  const scopeId = useId();
  const [query, setQuery] = useState("");
  const name = query.trim();
  const search = personKey(name);
  // A full name wins; a short name or nickname counts only when it names one person.
  const shortMatches = search ? people.filter((person) => isExactMatch(person, search)) : [];
  const exact = people.find((person) => personKey(person.name) === search) ??
    (shortMatches.length === 1 ? shortMatches[0] : undefined);
  const disabled = busy || faceCount === 0;
  const alreadyAssigned = Boolean(currentPersonName && personKey(exact?.name ?? name) === personKey(currentPersonName));
  const canAssign = !alreadyAssigned && !disabled && peopleStatus === "ready" && !!name;
  const targetDescription = !name || peopleStatus !== "ready" || alreadyAssigned ? undefined : exact
    ? `Vorhandenes Profil „${exact.name}“ verwenden.` : "Kein vorhandenes Profil mit diesem Namen gefunden.";

  const submit = () => {
    if (canAssign) onAssign(exact?.name ?? name);
  };

  const count = faceCount === 1 ? "1 Gesicht" : `${faceCount} Gesichter`;
  const actionLabel = explicitScope && name && !alreadyAssigned
    ? exact ? `${count} „${exact.name}“ zuordnen` : `„${name}“ anlegen und ${count} zuordnen`
    : !name || alreadyAssigned
    ? "Person zuweisen"
    : exact
      ? "„" + exact.name + "“ zuweisen"
      : "„" + name + "“ anlegen und zuweisen";

  return (
    <div className="cluster-assignment-workflow">
      <div className="cluster-assign-bar">
        <PersonCombobox people={people} label="Person suchen oder neuen Namen eingeben"
          placeholder="Person suchen oder neu anlegen…" describedBy={targetDescription ? `${scopeId} ${scopeId}-target` : scopeId} value={query}
          disabled={disabled} onChange={setQuery} onSelect={(person) => setQuery(person.name)}
          onConfirm={exact ? submit : undefined} />
        <button className="cluster-action-button cluster-action-button--primary" type="button" disabled={!canAssign} onClick={submit}>
          {actionLabel}
        </button>
      </div>
      <p id={scopeId} className="cluster-assignment-workflow__scope">
        {explicitScope && faceCount === 0 ? "Keine Gesichter ausgewählt"
          : `${wholeGroup ? "Ganze Gruppe" : "Auswahl"} · ${count}`}
      </p>
      {targetDescription && <p id={`${scopeId}-target`} className="cluster-assignment-workflow__scope" role="status">{targetDescription}</p>}
      {alreadyAssigned && <p className="cluster-assignment-workflow__scope" role="status">
        Die Gesichter sind dieser Person bereits zugeordnet.
      </p>}
      {peopleStatus === "loading" && <p className="cluster-assignment-workflow__scope" role="status">Personen werden geladen …</p>}
      {peopleStatus === "error" && (
        <div className="review-workflow-feedback" role="alert">
          <span>Die Personenliste konnte nicht geladen werden.</span>
          <button type="button" className="secondary-button" disabled={busy} onClick={onRetry}>Erneut laden</button>
        </div>
      )}
    </div>
  );
}
