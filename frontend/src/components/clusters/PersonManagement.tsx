import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import {
  deletePerson,
  type FaceHistoryAction,
  invalidatePersonsCache,
  previewPersonName,
  renamePerson,
  updatePersonNames,
  type PersonNamePreview,
} from "../../utils/api";
import type { PersonDirectoryEntry } from "../../utils/personDirectoryApi";
import { matchesPerson } from "../../utils/personNameCore";
import { listPersons } from "../../utils/personNames";
import PersonCombobox, { personKey, type PersonOption } from "./PersonCombobox";
import "./person-management.css";

type Person = Pick<
  PersonDirectoryEntry,
  | "id"
  | "name"
  | "photo_count"
  | "assignment_library_id"
  | "first_name"
  | "last_name"
  | "nickname"
  | "name_needs_review"
  | "label"
>;

/** Cleans a name part like the server does: no edge or double spaces, empty means unset. */
const cleanPart = (value: string): string | null =>
  value.normalize("NFC").trim().replace(/\s+/g, " ") || null;
const PREVIEW_DELAY_MS = 200;

/** What a saved change tells the user; `historyActionId` is set when the change can be undone. */
export interface PersonChangeOutcome {
  message: string;
  historyActionId?: string;
}

interface Props {
  person: Person;
  reviewScope?: { sourceName: string; mergeTarget?: PersonOption };
  onClose: () => void;
  onChanged: (personId?: number, outcome?: PersonChangeOutcome) => void;
}

/** The answer of a name change; servers that journal the change add `history_action`. */
type ChangeResult = { person_id: number; history_action?: FaceHistoryAction | null };

type Mode = "rename" | "merge" | "remove";
type ArchiveDestination = Parameters<typeof deletePerson>[1];
type Confirmation =
  { kind: "merge"; target: PersonOption } | { kind: "remove"; destination: ArchiveDestination };

const DESTINATIONS: Record<ArchiveDestination, string> = {
  unassigned: "Ohne Namen",
  unknown_person: "Unbekannte Personen",
  not_face: "Keine Gesichter",
};

export default function PersonManagement({ person, reviewScope, onClose, onChanged }: Props) {
  const { current: expectedLibraryId } = useRef(person.assignment_library_id);
  const dialogRef = useRef<HTMLElement>(null);
  const fullNameField = useRef<HTMLInputElement>(null);
  const mounted = useRef(false);
  const saving = useRef(false);
  const titleId = useId();
  const mergeHelpId = useId();
  const firstId = useId();
  const lastId = useId();
  const nicknameId = useId();
  const firstHintId = useId();
  const nicknameHintId = useId();
  const [mode, setMode] = useState<Mode>(reviewScope?.mergeTarget ? "merge" : "rename");
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  // Servers without name parts leave the fields undefined; the whole name is then the first name.
  const [original] = useState(() => {
    const partless =
      person.first_name === undefined &&
      person.last_name === undefined &&
      person.nickname === undefined;
    return {
      // The name the form started from: a rename elsewhere must not mix with these parts.
      name: person.name,
      first: partless ? cleanPart(person.name) : cleanPart(person.first_name ?? ""),
      last: cleanPart(person.last_name ?? ""),
      nickname: cleanPart(person.nickname ?? ""),
    };
  });
  const [first, setFirst] = useState(original.first ?? "");
  const [last, setLast] = useState(original.last ?? "");
  const [nickname, setNickname] = useState(original.nickname ?? "");
  const [fullNameInput, setFullNameInput] = useState<string | null>(null);
  const [editingFullName, setEditingFullName] = useState(false);
  const [preview, setPreview] = useState<PersonNamePreview | null>(null);
  const [query, setQuery] = useState(reviewScope?.mergeTarget?.name ?? "");
  const [targetId, setTargetId] = useState<number | null>(reviewScope?.mergeTarget?.id ?? null);
  const [destination, setDestination] = useState<ArchiveDestination | "">("");
  const [people, setPeople] = useState<PersonOption[] | null>(null);
  const [listError, setListError] = useState(false);
  const [listRevision, setListRevision] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useModalFocus(
    dialogRef,
    onClose,
    !busy,
    true,
    (target) =>
      target instanceof HTMLElement && target.matches('[role="combobox"][aria-expanded="true"]'),
  );
  useLayoutEffect(() => {
    dialogRef.current
      ?.querySelector<HTMLElement>("[data-initial-focus]")
      ?.focus({ preventScroll: true });
  }, [mode, confirmation]);
  useLayoutEffect(() => {
    if (editingFullName) fullNameField.current?.focus();
  }, [editingFullName]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    void listPersons()
      .then((items: PersonOption[]) => {
        if (active) setPeople(items.filter(({ id }) => id !== person.id));
      })
      .catch(() => {
        if (active) setListError(true);
      });
    return () => {
      active = false;
    };
  }, [person.id, listRevision]);

  const firstPart = cleanPart(first);
  const lastPart = cleanPart(last);
  const nicknamePart = cleanPart(nickname);
  const partsChanged =
    firstPart !== original.first ||
    lastPart !== original.last ||
    nicknamePart !== original.nickname;
  // Changing first or last name suggests "Vorname Nachname" as the new full name;
  // a nickname alone never touches it, and the user may overwrite the suggestion.
  const nameFieldsChanged = firstPart !== original.first || lastPart !== original.last;
  const suggestedName = [firstPart, lastPart].filter(Boolean).join(" ");
  const proposedName =
    fullNameInput !== null
      ? (cleanPart(fullNameInput) ?? "")
      : nameFieldsChanged && suggestedName
        ? suggestedName
        : original.name;
  // Only a visible difference counts: cleaning spaces or Unicode alone never renames.
  const nameChanged = proposedName !== original.name && proposedName !== cleanPart(original.name);
  const hasAnyPart = Boolean(firstPart || lastPart || nicknamePart);
  const needsReview = person.name_needs_review === true;
  const localMatch = nameChanged
    ? people?.find((item) => personKey(item.name) === personKey(proposedName))
    : undefined;
  const serverConflictId = nameChanged ? preview?.name_conflict?.id : undefined;
  const match =
    localMatch ??
    (serverConflictId !== undefined
      ? people?.find(({ id }) => id === serverConflictId)
      : undefined);
  const target = people?.find(({ id }) => id === targetId);
  const searching = query.trim();
  const hasMatches = people?.some((item) => matchesPerson(item, searching));

  const previewKey = JSON.stringify([
    firstPart,
    lastPart,
    nicknamePart,
    nameChanged ? proposedName : null,
  ]);
  useEffect(() => {
    if (mode !== "rename" || confirmation || (!partsChanged && !nameChanged)) {
      setPreview(null);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void previewPersonName(
        {
          personId: person.id,
          first_name: firstPart,
          last_name: lastPart,
          nickname: nicknamePart,
          name: nameChanged ? proposedName : undefined,
        },
        controller.signal,
      ).then(
        (result) => {
          if (!controller.signal.aborted) setPreview(result);
        },
        () => {
          if (!controller.signal.aborted) setPreview(null);
        },
      );
    }, PREVIEW_DELAY_MS);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
    // previewKey covers every input of the request.
  }, [previewKey, mode, confirmation, person.id]);
  const photoCount = person.photo_count.toLocaleString("de-DE");
  const photoScope =
    photoCount + (person.photo_count === 1 ? " Foto im Profil" : " Fotos im Profil");

  const changeMode = (next: Mode) => {
    setError(null);
    setConfirmation(null);
    setMode(next);
  };

  const reloadPeople = () => {
    setError(null);
    setListError(false);
    setPeople(null);
    setConfirmation(null);
    invalidatePersonsCache();
    setListRevision((value) => value + 1);
  };

  const write = async (
    action: () => Promise<ChangeResult | undefined>,
    describe: (result?: ChangeResult) => string,
  ) => {
    if (saving.current) return;
    saving.current = true;
    setError(null);
    setBusy(true);
    try {
      const result = await action();
      if (mounted.current) {
        onChanged(result?.person_id, {
          message: describe(result),
          historyActionId: result?.history_action?.id,
        });
      }
    } catch (failure) {
      const conflict = (failure as { conflict?: { id: number } }).conflict;
      const conflictTarget = conflict ? people?.find(({ id }) => id === conflict.id) : undefined;
      if (conflictTarget && mounted.current) {
        setConfirmation({ kind: "merge", target: conflictTarget });
      } else if (mounted.current) {
        setError(
          failure instanceof Error
            ? failure.message
            : "Die Änderung konnte nicht gespeichert werden.",
        );
      }
    } finally {
      saving.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (saving.current) return;
    setError(null);
    if (confirmation?.kind === "merge") {
      const { target } = confirmation;
      void write(
        () =>
          renamePerson(
            person.id,
            target.name,
            target.id,
            expectedLibraryId,
            reviewScope?.sourceName ?? person.name,
          ),
        () => `„${person.name}“ wurde mit „${target.name}“ zusammengeführt.`,
      );
    } else if (confirmation?.kind === "remove") {
      const { destination } = confirmation;
      void write(
        async () => {
          await deletePerson(person.id, destination, expectedLibraryId);
          return undefined;
        },
        () =>
          `„${person.name}“ wurde entfernt. Die Gesichter sind jetzt unter „${DESTINATIONS[destination]}“.`,
      );
    } else if (mode === "rename" && canSaveNames) {
      if (match) setConfirmation({ kind: "merge", target: match });
      else {
        const shownAs =
          preview?.label || (nameChanged ? proposedName : person.label || person.name);
        void write(
          () =>
            updatePersonNames(person.id, {
              first_name: firstPart,
              last_name: lastPart,
              nickname: nicknamePart,
              expectedName: original.name,
              name: nameChanged ? proposedName : undefined,
              confirmReview: needsReview,
              expectedLibraryId,
              expectedSourceName: reviewScope?.sourceName ?? person.name,
            }),
          () => `Name gespeichert. Angezeigt als „${shownAs}“.`,
        );
      }
    } else if (mode === "merge" && target) {
      setConfirmation({ kind: "merge", target });
    } else if (mode === "remove" && destination) {
      setConfirmation({ kind: "remove", destination });
    }
  };

  const canSaveNames =
    Boolean(people) &&
    hasAnyPart &&
    Boolean(proposedName) &&
    (partsChanged || nameChanged || needsReview);

  const title =
    confirmation?.kind === "merge"
      ? "Personen zusammenführen"
      : confirmation?.kind === "remove"
        ? "Person entfernen"
        : "Person verwalten";
  const actionLabel =
    confirmation?.kind === "merge"
      ? "Personen zusammenführen"
      : confirmation?.kind === "remove"
        ? "Person entfernen"
        : mode === "merge" || (match && mode === "rename")
          ? "Zusammenführung prüfen"
          : mode === "remove"
            ? "Entfernen prüfen"
            : needsReview && !partsChanged && !nameChanged
              ? "Übernehmen"
              : "Name speichern";
  const canSubmit =
    confirmation || (mode === "rename" ? canSaveNames : mode === "merge" ? target : destination);

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !saving.current) onClose();
      }}
    >
      <section
        className="cluster-action-modal cluster-action-modal--narrow person-management"
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={busy}
      >
        <header className="cluster-action-modal__header">
          <div>
            <h2 id={titleId} tabIndex={-1} data-initial-focus={confirmation ? true : undefined}>
              {title}
            </h2>
            {!confirmation && <p>{person.name}</p>}
          </div>
          <button
            type="button"
            className="modal-close-button"
            onClick={onClose}
            disabled={busy}
            aria-label="Schließen"
          >
            ×
          </button>
        </header>

        {!confirmation && !reviewScope && (
          <nav className="person-management__modes" aria-label="Personenaktionen">
            {(
              [
                ["rename", "Name", "Name ändern"],
                ["merge", "Zusammenführen", undefined],
                ["remove", "Entfernen", undefined],
              ] as const
            ).map(([key, label, accessibleLabel]) => (
              <button
                type="button"
                className="secondary-button"
                key={key}
                aria-pressed={mode === key}
                aria-label={accessibleLabel}
                disabled={busy}
                onClick={() => changeMode(key)}
              >
                {label}
              </button>
            ))}
          </nav>
        )}

        <form className="person-management__form" onSubmit={submit}>
          <div className="person-management__body">
            {confirmation?.kind === "merge" ? (
              <div className="person-management__confirmation">
                <p>
                  <strong>{person.name}</strong> wird mit{" "}
                  <strong>{confirmation.target.name}</strong> zusammengeführt.
                </p>
                <p>
                  {photoScope}. Alle zugeordneten Gesichter wechseln zu „{confirmation.target.name}
                  “. Dieser Name bleibt sichtbar.
                </p>
              </div>
            ) : confirmation?.kind === "remove" ? (
              <div className="person-management__confirmation">
                <p>
                  <strong>{person.name}</strong> wird aus dem Personenverzeichnis entfernt.
                </p>
                <p>
                  {photoScope}. Zugeordnete Gesichter wechseln zu „
                  {DESTINATIONS[confirmation.destination]}“. Die Originalfotos bleiben in der
                  Bibliothek.
                </p>
              </div>
            ) : mode === "rename" ? (
              <>
                {reviewScope && (
                  <p>Der neue Name gilt für die gesamte Person und alle zugeordneten Gesichter.</p>
                )}
                {needsReview && (
                  <p role="note" className="person-management__review-hint">
                    Prüfe Vor- und Nachnamen. Die Namen wurden automatisch aufgeteilt.
                  </p>
                )}
                <div className="person-management__name-parts">
                  <div className="person-management__field">
                    <label htmlFor={firstId}>Vorname</label>
                    <input
                      id={firstId}
                      type="text"
                      className="cluster-assignment-form__input"
                      value={first}
                      aria-describedby={firstHintId}
                      onChange={(event) => setFirst(event.target.value)}
                      disabled={busy}
                      data-initial-focus
                    />
                    <span id={firstHintId} className="person-management__hint">
                      Mit Zweitnamen
                    </span>
                  </div>
                  <div className="person-management__field">
                    <label htmlFor={lastId}>Nachname</label>
                    <input
                      id={lastId}
                      type="text"
                      className="cluster-assignment-form__input"
                      value={last}
                      onChange={(event) => setLast(event.target.value)}
                      disabled={busy}
                    />
                  </div>
                </div>
                <div className="person-management__field">
                  <label htmlFor={nicknameId}>
                    Spitzname <span>(optional)</span>
                  </label>
                  <input
                    id={nicknameId}
                    type="text"
                    className="cluster-assignment-form__input"
                    value={nickname}
                    aria-describedby={nicknameHintId}
                    onChange={(event) => setNickname(event.target.value)}
                    disabled={busy}
                  />
                  <span id={nicknameHintId} className="person-management__hint">
                    Wird statt des Vornamens gezeigt.
                  </span>
                </div>
                {!hasAnyPart && (
                  <p role="status">Gib mindestens einen Vornamen, Nachnamen oder Spitznamen an.</p>
                )}
                <div className="person-management__full-name">
                  {editingFullName ? (
                    <label className="person-management__field">
                      Vollständiger Name
                      <input
                        ref={fullNameField}
                        type="text"
                        className="cluster-assignment-form__input"
                        value={fullNameInput ?? proposedName}
                        onChange={(event) => setFullNameInput(event.target.value)}
                        disabled={busy}
                      />
                    </label>
                  ) : (
                    <p className="person-management__name-summary">
                      <span>
                        Vollständiger Name: <strong>{proposedName || original.name}</strong>
                        {nameChanged && <> (bisher: {original.name})</>}
                      </span>
                      <button
                        type="button"
                        className="link-button"
                        disabled={busy}
                        onClick={() => {
                          setFullNameInput(nameChanged ? proposedName : original.name);
                          setEditingFullName(true);
                        }}
                      >
                        Ändern
                      </button>
                    </p>
                  )}
                </div>
                <div className="person-management__preview" role="status" aria-live="polite">
                  <p>
                    Angezeigt als <strong>{preview?.label || person.label || person.name}</strong>
                  </p>
                  {(preview?.affected ?? [])
                    .filter(({ id }) => id !== person.id)
                    .slice(0, 3)
                    .map((other) => (
                      <p key={other.id}>
                        {other.name} wird künftig als „{other.label_after}“ angezeigt.
                      </p>
                    ))}
                </div>
                {match && nameChanged && (
                  <p role="status">
                    „{match.name}“ ist schon vergeben. Du kannst die Zusammenführung prüfen oder dem
                    vollständigen Namen einen Zusatz geben, etwa „{proposedName} (Oma)“.
                  </p>
                )}
              </>
            ) : mode === "merge" ? (
              <>
                <p id={mergeHelpId}>Wähle die Person, deren Name erhalten bleiben soll.</p>
                <PersonCombobox
                  people={people ?? []}
                  label="Zielperson suchen"
                  placeholder="Nach einer Person suchen"
                  value={query}
                  disabled={busy}
                  describedBy={mergeHelpId}
                  initialFocus
                  onChange={(value) => {
                    setQuery(value);
                    setTargetId(null);
                  }}
                  onSelect={(option) => {
                    setQuery(option.name);
                    setTargetId(option.id);
                  }}
                />
                {people && !hasMatches && (
                  <p role="status">
                    {searching
                      ? "Keine passende Person gefunden."
                      : "Es gibt keine weitere Person zum Zusammenführen."}
                  </p>
                )}
              </>
            ) : (
              <label className="person-management__field">
                Wohin sollen die zugeordneten Gesichter?
                <select
                  className="app-select"
                  value={destination}
                  disabled={busy}
                  data-initial-focus
                  onChange={(event) =>
                    setDestination(event.target.value as ArchiveDestination | "")
                  }
                >
                  <option value="">Bereich auswählen</option>
                  {Object.entries(DESTINATIONS).map(([key, name]) => (
                    <option key={key} value={key}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {!confirmation && mode !== "remove" && !people && !listError && (
              <p role="status">Personen werden geladen …</p>
            )}
            {!confirmation && mode !== "remove" && listError && (
              <p role="alert">Die Personenliste konnte nicht geladen werden.</p>
            )}
            {error && (
              <p role="alert" className="person-management__error">
                {error}
              </p>
            )}
            {mode !== "remove" && (error || listError) && (
              <button
                type="button"
                className="secondary-button person-management__retry"
                onClick={reloadPeople}
                disabled={busy}
              >
                Personenliste erneut laden
              </button>
            )}
          </div>

          <footer className="person-management__actions">
            {confirmation && (
              <button
                type="button"
                className="secondary-button"
                onClick={() => {
                  setError(null);
                  setConfirmation(null);
                }}
                disabled={busy}
              >
                Zurück
              </button>
            )}
            <button
              className="primary-button"
              data-destructive={confirmation?.kind === "remove" || undefined}
              type="submit"
              disabled={!canSubmit || busy}
            >
              {busy ? "Wird gespeichert …" : actionLabel}
            </button>
          </footer>
        </form>
      </section>
    </div>
  );
}
