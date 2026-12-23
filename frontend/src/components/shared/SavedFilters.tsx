import SearchField from "./SearchField";
import ConfirmActionDialog from "./ConfirmActionDialog";
import { useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { useModalFocus } from "../../hooks/useModalFocus";
import { API_BASE, apiFetch } from "../../utils/api";
import {
  getVerifiedWorkspaceLibraryId,
  subscribeToVerifiedLibraryIdentity,
} from "../../utils/events";
import {
  MAX_SAVED_FILTERS,
  type PhotoFilter,
  type ReviewFilter,
  type SavedFilter,
} from "../../utils/savedFilters";
import "./saved-filters.css";

interface FilterProps<T> {
  value: T;
  onApply: (value: T) => void;
  canSave?: boolean;
  compact?: boolean;
}

interface FilterAvailability {
  unavailableReason?: string;
}

type FilterKind = "photos" | "review";
type FilterChange<T> =
  | { action: "create"; id: string; name: string; filter: T }
  | { action: "rename"; id: string; name: string }
  | { action: "delete"; id: string };

interface FilterDialogProps<T> extends FilterProps<T>, FilterAvailability {
  kind: FilterKind;
  libraryId: string;
  onClose: () => void;
}

async function requestFilters<T>(
  kind: FilterKind,
  libraryId: string,
  signal: AbortSignal,
  change?: FilterChange<T>,
): Promise<SavedFilter<T>[]> {
  const query = new URLSearchParams({ library_id: libraryId });
  const response = await apiFetch(`${API_BASE}/ui-preferences/saved-filters/${kind}?${query}`, {
    signal,
    ...(change && {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(change),
    }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => undefined);
    throw new Error(
      typeof body?.detail === "string" ? body.detail : "Die Filteranfrage ist fehlgeschlagen.",
    );
  }
  return await response.json();
}

function FilterDialog<T>({
  kind,
  libraryId,
  value,
  canSave = true,
  unavailableReason,
  onApply,
  onClose,
}: FilterDialogProps<T>) {
  const [name, setName] = useState("");
  const [editing, setEditing] = useState<string>();
  const [notice, setNotice] = useState("");
  const [entries, setEntries] = useState<SavedFilter<T>[]>();
  const [query, setQuery] = useState("");
  const [removing, setRemoving] = useState<SavedFilter<T>>();
  const closeButton = useRef<HTMLButtonElement>(null);
  const matches = entries?.filter((entry) =>
    entry.name.toLocaleLowerCase("de").includes(query.trim().toLocaleLowerCase("de")),
  );
  const [failure, setFailure] = useState("");
  const [retry, setRetry] = useState(0);
  const [saving, setSaving] = useState(false);
  const activeRequest = useRef<AbortController>();
  const dialog = useRef<HTMLElement>(null);
  const nameInput = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const nameId = useId();
  const canCreate = canSave && entries && entries.length < MAX_SAVED_FILTERS;
  useModalFocus(dialog, onClose, !saving);

  useEffect(() => {
    const request = new AbortController();
    void requestFilters<T>(kind, libraryId, request.signal)
      .then((values) => {
        if (!request.signal.aborted) setEntries(values);
      })
      .catch((error: Error) => {
        if (!request.signal.aborted) setFailure(error.message);
      });
    return () => {
      request.abort();
      activeRequest.current?.abort();
    };
  }, [kind, libraryId, retry]);

  const mutate = async (change: FilterChange<T>) => {
    if (activeRequest.current || getVerifiedWorkspaceLibraryId() !== libraryId) return false;
    const request = new AbortController();
    activeRequest.current = request;
    setSaving(true);
    setFailure("");
    setNotice("");
    try {
      const updated = await requestFilters(kind, libraryId, request.signal, change);
      if (request.signal.aborted) return false;
      setEntries(updated);
      return true;
    } catch (error) {
      if (change.action === "delete") throw error;
      if (!request.signal.aborted)
        setFailure(
          error instanceof Error ? error.message : "Der Filter konnte nicht gespeichert werden.",
        );
      return false;
    } finally {
      activeRequest.current = undefined;
      if (!request.signal.aborted) setSaving(false);
    }
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || getVerifiedWorkspaceLibraryId() !== libraryId) return;
    if (editing) {
      if (!(await mutate({ action: "rename", id: editing, name: trimmed }))) return;
    } else {
      if (!canCreate) return;
      const id =
        globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      if (!(await mutate({ action: "create", id, name: trimmed, filter: value }))) return;
    }
    setQuery("");
    setNotice(editing ? "Filter umbenannt." : "Filter zur Liste hinzugefügt.");
    setEditing(undefined);
    setName("");
  };

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (!saving && event.target === event.currentTarget) onClose();
      }}
    >
      <section
        ref={dialog}
        className="saved-filters"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <header className="saved-filters__heading">
          <h2 id={titleId}>Gespeicherte Filter</h2>
          <button
            type="button"
            ref={closeButton}
            className="modal-close-button"
            aria-label="Gespeicherte Filter schließen"
            disabled={saving}
            onClick={onClose}
          >
            ×
          </button>
        </header>
        {!entries && !failure && <p role="status">Gespeicherte Filter werden geladen …</p>}
        {entries && (entries.length > 5 || query) && (
          <SearchField
            label="Gespeicherte Filter suchen"
            value={query}
            onChange={setQuery}
            disabled={saving}
          />
        )}
        {entries && !entries.length && <p>Noch keine Filter gespeichert.</p>}
        {matches && query.trim() && !matches.length && (
          <p role="status">Kein passender Filter gefunden.</p>
        )}
        {matches && matches.length > 0 && (
          <ul className="saved-filters__list">
            {matches.map((entry) => (
              <li key={entry.id}>
                <button
                  type="button"
                  className="secondary-button saved-filters__open"
                  title={entry.name}
                  disabled={saving}
                  onClick={() => {
                    if (getVerifiedWorkspaceLibraryId() !== libraryId) return;
                    onApply(entry.filter);
                    onClose();
                  }}
                >
                  {entry.name}
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  aria-label={`„${entry.name}“ umbenennen`}
                  disabled={saving}
                  onClick={() => {
                    setEditing(entry.id);
                    setName(entry.name);
                    setNotice("");
                    requestAnimationFrame(() => nameInput.current?.focus());
                  }}
                >
                  Umbenennen
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  aria-label={`„${entry.name}“ löschen`}
                  disabled={saving}
                  onClick={() => setRemoving(entry)}
                >
                  Löschen …
                </button>
              </li>
            ))}
          </ul>
        )}
        {removing && (
          <ConfirmActionDialog
            title="Gespeicherten Filter löschen?"
            confirmLabel="Filter löschen"
            returnFocusRef={closeButton}
            onClose={() => setRemoving(undefined)}
            onConfirm={async () => {
              if (!(await mutate({ action: "delete", id: removing.id })))
                throw new Error("Die Bibliothek hat sich geändert. Öffne die Filter erneut.");
              if (editing === removing.id) {
                setEditing(undefined);
                setName("");
              }
              setNotice("Filter gelöscht.");
            }}
          >
            <p>
              „{removing.name}“ aus den gespeicherten Filtern entfernen? Deine Fotos und die
              aktuelle Ansicht bleiben erhalten.
            </p>
          </ConfirmActionDialog>
        )}
        {(editing || canCreate) && (
          <form className="saved-filters__form" onSubmit={submit}>
            <label htmlFor={nameId}>
              {editing ? "Neuer Name" : "Name für den aktuellen Filter"}
            </label>
            <input
              ref={nameInput}
              id={nameId}
              maxLength={64}
              value={name}
              readOnly={saving}
              onChange={(event) => {
                setName(event.target.value);
                setNotice("");
              }}
            />
            <button type="submit" className="primary-button" disabled={saving || !name.trim()}>
              {editing ? "Namen speichern" : "Aktuellen Filter speichern"}
            </button>
            {editing && (
              <button
                type="button"
                className="secondary-button"
                disabled={saving}
                onClick={() => {
                  setEditing(undefined);
                  setName("");
                }}
              >
                Abbrechen
              </button>
            )}
          </form>
        )}
        {entries && !canCreate && canSave && (
          <p>Die Höchstzahl gespeicherter Filter ist erreicht.</p>
        )}
        {!canSave && <p>{unavailableReason}</p>}
        {notice && <p role="status">{notice}</p>}
        {failure && <p role="alert">{failure}</p>}
        {failure && !entries && (
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              setFailure("");
              setRetry((current) => current + 1);
            }}
          >
            Erneut versuchen
          </button>
        )}
      </section>
    </div>
  );
}

function FilterButton<T>(props: FilterProps<T> & FilterAvailability & { kind: FilterKind }) {
  const libraryId = useSyncExternalStore(
    subscribeToVerifiedLibraryIdentity,
    getVerifiedWorkspaceLibraryId,
  );
  const [openForLibrary, setOpenForLibrary] = useState<string>();
  return (
    <>
      <button
        type="button"
        className="secondary-button saved-filters-trigger"
        aria-haspopup="dialog"
        aria-label={props.compact ? "Gespeicherte Filter" : undefined}
        disabled={!libraryId}
        onClick={() => setOpenForLibrary(libraryId)}
      >
        {props.compact ? "Filter" : "Gespeicherte Filter"}
      </button>
      {libraryId &&
        libraryId === openForLibrary &&
        createPortal(
          <FilterDialog
            {...props}
            libraryId={libraryId}
            onClose={() => setOpenForLibrary(undefined)}
          />,
          document.body,
        )}
    </>
  );
}

const PHOTO_STATUSES = new Set(["active", "unknown_person", "not_face", "unassigned"]);

function isOptionalIsoDay(day: string | undefined) {
  if (day === undefined) return true;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || day.startsWith("0000")) return false;
  const parsed = new Date(`${day}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === day;
}

export function SavedPhotoFilters({ value, canSave = true, onApply }: FilterProps<PhotoFilter>) {
  const fits =
    value.search.length <= 1024 &&
    [value.folders, value.persons, value.statuses].every(
      (entries) =>
        entries.length <= 100 && entries.every((item) => item.trim().length && item.length <= 4096),
    ) &&
    value.statuses.every((status) => PHOTO_STATUSES.has(status)) &&
    isOptionalIsoDay(value.fromDate) &&
    isOptionalIsoDay(value.toDate) &&
    (!value.fromDate || !value.toDate || value.fromDate <= value.toDate) &&
    (value.favoritesOnly === undefined || typeof value.favoritesOnly === "boolean");
  const hasConditions = Boolean(
    value.search ||
    value.folders.length ||
    value.persons.length ||
    value.statuses.length ||
    value.fromDate ||
    value.toDate ||
    value.favoritesOnly,
  );
  const reason = !canSave
    ? "In Alben und Sonderauswahlen kannst du gespeicherte Filter öffnen. Zum Speichern öffne zuerst die Bilderübersicht."
    : !hasConditions
      ? "Wähle zuerst Suche, Ordner, Personen, Status oder Zeitraum, um einen Filter zu speichern."
      : "Verkleinere die aktuelle Filterauswahl, um sie zu speichern.";
  return (
    <FilterButton
      kind="photos"
      value={value}
      onApply={onApply}
      canSave={canSave && fits && hasConditions}
      unavailableReason={reason}
    />
  );
}

export function SavedReviewFilters({
  canSave = true,
  value,
  onApply,
  compact,
}: FilterProps<ReviewFilter>) {
  const reason = canSave
    ? "Kürze den Suchbegriff, um diesen Filter zu speichern."
    : "Öffne die allgemeine Gesichtsprüfung, um einen Filter zu speichern.";
  return (
    <FilterButton
      kind="review"
      compact={compact}
      value={value}
      onApply={onApply}
      canSave={canSave && value.search.length <= 1024}
      unavailableReason={reason}
    />
  );
}
