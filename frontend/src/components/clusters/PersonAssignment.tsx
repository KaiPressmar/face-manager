import { useId, useState } from "react";
import { countWithLabel } from "../../utils/germanFormatting";
import { resolveAssignmentTarget } from "../../utils/personNameCore";
import PersonCombobox, { personKey, type PersonOption } from "./PersonCombobox";

export type { PersonOption } from "./PersonCombobox";

interface Props {
  people: PersonOption[];
  peopleStatus: "idle" | "loading" | "ready" | "error";
  busy: boolean;
  faceCount: number;
  wholeGroup: boolean;
  currentPersonName?: string;
  explicitScope?: boolean;
  /** Accessible name of the name field; distinct when two assignment forms are visible together. */
  inputLabel?: string;
  /**
   * Person the app proposes for exactly these faces, offered as a one-click chip „Das ist …“.
   * Accepting goes through the suggestion API, so it is recorded as an accepted suggestion and not as
   * a manual assignment. The parent offers it only while the faces in scope are the suggested group;
   * Enter in an empty field accepts it.
   */
  suggestion?: { personName: string; onAccept: () => void };
  onRetry: () => void;
  onAssign: (name: string) => void;
}

export default function PersonAssignment({
  people,
  peopleStatus,
  busy,
  faceCount,
  wholeGroup,
  currentPersonName,
  explicitScope,
  inputLabel = "Person suchen oder neuen Namen eingeben",
  suggestion,
  onRetry,
  onAssign,
}: Props) {
  const scopeId = useId();
  const [query, setQuery] = useState("");
  const name = query.trim();
  // A full name wins; a short name or nickname counts only when it names one person.
  const { exact, candidates } = resolveAssignmentTarget(people, name);
  // Existing people match the typed text but none is meant exactly: choosing one is required,
  // creating a new person stays possible as a deliberate secondary action.
  const ambiguous = candidates.length > 0;
  const disabled = busy || faceCount === 0;
  const alreadyAssigned = Boolean(
    currentPersonName && personKey(exact?.name ?? name) === personKey(currentPersonName),
  );
  const ready = !alreadyAssigned && !disabled && peopleStatus === "ready" && !!name;
  const canAssign = ready && !ambiguous;
  const targetDescription =
    !name || peopleStatus !== "ready" || alreadyAssigned
      ? undefined
      : exact
        ? `Vorhandenes Profil „${exact.name}“ verwenden.`
        : candidates.length === 1
          ? "1 passende Person – Enter übernimmt sie."
          : ambiguous
            ? `${countWithLabel(candidates.length, "passende Person", "passende Personen")} – bitte auswählen.`
            : "Kein vorhandenes Profil mit diesem Namen gefunden.";

  const submit = () => {
    if (canAssign) onAssign(exact?.name ?? name);
  };
  const acceptSuggestion =
    !busy && !disabled && suggestion && !name ? suggestion.onAccept : undefined;
  // Enter confirms an existing person or the proposed one, and never creates a person: a typo
  // would add a duplicate (#277). A new person is only created with the explicit button.
  // A partial name that fits exactly one person takes that person into the field, as choosing it from
  // the list would; the next Enter assigns, after the full name was visible.
  const onlyCandidate = candidates.length === 1 && !disabled ? candidates[0] : undefined;
  const confirm = exact
    ? submit
    : onlyCandidate
      ? () => setQuery(onlyCandidate.name)
      : acceptSuggestion;

  const count = countWithLabel(faceCount, "Gesicht", "Gesichter");
  // The button names its scope: „Alle 9 Gesichter …“ when it takes the whole group.
  const scopedCount = wholeGroup && faceCount > 1 ? `alle ${count}` : count;
  const actionLabel =
    ambiguous && !alreadyAssigned
      ? "Person auswählen"
      : explicitScope && name && !alreadyAssigned
        ? exact
          ? `${scopedCount.charAt(0).toUpperCase()}${scopedCount.slice(1)} „${exact.name}“ zuordnen`
          : `„${name}“ anlegen und ${scopedCount} zuordnen`
        : !name || alreadyAssigned
          ? "Person zuweisen"
          : exact
            ? "„" + exact.name + "“ zuweisen"
            : "„" + name + "“ anlegen und zuweisen";

  return (
    <div className="cluster-assignment-workflow">
      <div className="cluster-assign-bar">
        <PersonCombobox
          people={people}
          label={inputLabel}
          placeholder="Person suchen oder neu anlegen…"
          describedBy={targetDescription ? `${scopeId} ${scopeId}-target` : scopeId}
          value={query}
          disabled={disabled}
          onChange={setQuery}
          onSelect={(person) => setQuery(person.name)}
          onConfirm={confirm}
        />
        <button
          className="cluster-action-button cluster-action-button--primary"
          type="button"
          disabled={!canAssign}
          onClick={submit}
        >
          {actionLabel}
        </button>
        {ambiguous && ready && (
          <button className="secondary-button" type="button" onClick={() => onAssign(name)}>
            „{name}“ trotzdem neu anlegen
          </button>
        )}
      </div>
      {suggestion && !name && (
        <p className="cluster-assignment-workflow__scope cluster-assignment-workflow__suggestion">
          <button
            type="button"
            className="secondary-button"
            disabled={!acceptSuggestion}
            onClick={acceptSuggestion}
            aria-describedby={scopeId}
            title="Übernimmt den Vorschlag. Enter im leeren Namensfeld tut dasselbe."
          >
            Das ist {suggestion.personName}
          </button>
          <span className="cluster-assignment-workflow__hint" aria-hidden="true">
            Enter übernimmt
          </span>
        </p>
      )}
      <p id={scopeId} className="cluster-assignment-workflow__scope">
        {explicitScope && faceCount === 0
          ? "Keine Gesichter ausgewählt"
          : `${wholeGroup ? "Ganze Gruppe" : "Auswahl"} · ${count}`}
      </p>
      {targetDescription && (
        <p id={`${scopeId}-target`} className="cluster-assignment-workflow__scope" role="status">
          {targetDescription}
        </p>
      )}
      {alreadyAssigned && (
        <p className="cluster-assignment-workflow__scope" role="status">
          Die Gesichter sind dieser Person bereits zugeordnet.
        </p>
      )}
      {peopleStatus === "loading" && (
        <p className="cluster-assignment-workflow__scope" role="status">
          Personen werden geladen …
        </p>
      )}
      {peopleStatus === "error" && (
        <div className="review-workflow-feedback" role="alert">
          <span>Die Personenliste konnte nicht geladen werden.</span>
          <button type="button" className="secondary-button" disabled={busy} onClick={onRetry}>
            Erneut laden
          </button>
        </div>
      )}
    </div>
  );
}
