import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { identityColor } from "../../utils/colors";
import { countWithLabel } from "../../utils/germanFormatting";
import { pathBasename } from "../../utils/pathDisplay";
import { comparePersons, matchesPerson, personAccessibleName, type PersonLike } from "../../utils/personNameCore";
import { usePersonStore } from "../../utils/personNames";

export type LibrarySortBy = "date" | "folder";
export type LibrarySortDirection = "desc" | "asc";

/**
 * The backend reports faces without a person under this placeholder name
 * (`UNKNOWN_PERSON_LABEL` in storage.py). It is *not* the "unknown person"
 * review status, so it gets its own pinned chip and a clearer label.
 */
const UNASSIGNED_FILTER_VALUE = "Unbekannt";
const UNASSIGNED_FILTER_LABEL = "Nicht zugewiesen";

/** Archived review statuses, offered as their own pinned filters. */
const STATUS_FILTERS: { value: string; label: string; hint: string }[] = [
  {
    value: "unknown_person",
    label: "Als unbekannt aussortiert",
    hint: "Gesichter, die du bewusst als unbekannte Person aussortiert hast",
  },
  {
    value: "not_face",
    label: "Kein Gesicht",
    hint: "Fehlerkennungen, die du aussortiert hast",
  },
];

/** Chips shown before the person list collapses behind a "show more" step. */
const COLLAPSED_LIMIT = 12;
/** From this many persons on, searching beats scanning. */
const SEARCH_THRESHOLD = 8;

/**
 * Two sort dimensions in one control. Stacking "sort by" and "direction" as
 * separate labelled selects cost two boxes and four lines for what is really a
 * single decision.
 */
const SORT_OPTIONS: {
  value: string;
  label: string;
  sortBy: LibrarySortBy;
  direction: LibrarySortDirection;
}[] = [
  { value: "date:desc", label: "Neueste zuerst", sortBy: "date", direction: "desc" },
  { value: "date:asc", label: "Älteste zuerst", sortBy: "date", direction: "asc" },
  { value: "folder:asc", label: "Ordner A–Z", sortBy: "folder", direction: "asc" },
  { value: "folder:desc", label: "Ordner Z–A", sortBy: "folder", direction: "desc" },
];

interface LibraryFilterBarProps {
  persons: string[];
  selectedPersons: string[];
  onPersonsChange: (persons: string[]) => void;

  sortBy: LibrarySortBy;
  sortDirection: LibrarySortDirection;
  onSortChange: (sortBy: LibrarySortBy, direction: LibrarySortDirection) => void;

  selectedFolders: string[];
  onRemoveFolder: (folder: string) => void;
  onOpenFolderFilter: () => void;

  /** Matches for the active filter. `null` while still loading. */
  resultCount: number | null;
  /** Unfiltered size of the library, to show "162 von 3.000". */
  totalCount?: number | null;
  resultNoun: string;
  resultSingular: string;
  resultsUnavailable?: boolean;

  /** Archived statuses to include. Omit to hide those filters entirely. */
  faceStatuses?: string[];
  onFaceStatusesChange?: (statuses: string[]) => void;
  onResetFilters?: () => void;
  photoSearch?: React.ReactNode;
  actions?: React.ReactNode;
  photoTools?: React.ReactNode;
  activeFilters?: React.ReactNode;
  photoPanelContext?: number;

  /** Optional extra compact control, e.g. the face-overlay toggle. */
  children?: React.ReactNode;
}

const LibraryFilterBar: React.FC<LibraryFilterBarProps> = ({
  persons,
  selectedPersons,
  onPersonsChange,
  sortBy,
  sortDirection,
  onSortChange,
  selectedFolders,
  onRemoveFolder,
  onOpenFolderFilter,
  resultCount,
  totalCount = null,
  resultNoun,
  resultSingular,
  resultsUnavailable = false,
  faceStatuses,
  onFaceStatusesChange,
  onResetFilters,
  photoSearch,
  actions,
  photoTools,
  activeFilters,
  photoPanelContext,
  children,
}) => {
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const filtersId = useId();
  const filtersPanel = useRef<HTMLDivElement>(null);
  const filtersToggle = useRef<HTMLButtonElement>(null);
  const sortControl = useRef<HTMLSelectElement>(null);
  const photoPanel = photoPanelContext !== undefined;

  useEffect(() => {
    if (photoPanel) setFiltersOpen(false);
  }, [photoPanel, photoPanelContext]);

  useEffect(() => {
    if (!photoPanel || !filtersOpen) return;
    const dismissOutside = (event: Event) => {
      if (!(event.target instanceof Node) ||
          filtersPanel.current?.contains(event.target) ||
          filtersToggle.current?.contains(event.target) ||
          document.querySelector('[aria-modal="true"]')) return;
      setFiltersOpen(false);
    };
    document.addEventListener("pointerdown", dismissOutside);
    document.addEventListener("focusin", dismissOutside);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside);
      document.removeEventListener("focusin", dismissOutside);
    };
  }, [photoPanel, filtersOpen]);

  const dismissFilters = () => {
    filtersToggle.current?.focus({ preventScroll: true });
    setFiltersOpen(false);
  };

  const selectedSet = useMemo(() => new Set(selectedPersons), [selectedPersons]);

  const { index: personIndex } = usePersonStore();
  /** Filter values stay the full `name`; only the display uses the short label. */
  const infoOf = (name: string): PersonLike & { label: string } => {
    const record = personIndex.find(name);
    return record ?? { name, label: name };
  };
  const labelOf = (name: string) => infoOf(name).label;
  const chipNames = (name: string) => {
    const label = labelOf(name);
    return { label, title: label !== name ? name : undefined, accessible: personAccessibleName(label, name) };
  };

  const orderedPersons = useMemo(() => {
    const all = Array.from(new Set([...persons, ...selectedPersons])).filter(
      (person) => person !== UNASSIGNED_FILTER_VALUE,
    );
    const lookup = (name: string): PersonLike => personIndex.find(name) ?? { name, label: name };
    return all.sort((a, b) => comparePersons(lookup(a), lookup(b)));
  }, [persons, selectedPersons, personIndex]);

  const query = search.trim();
  const filteredPersons = useMemo(
    () =>
      query
        ? orderedPersons.filter((person) =>
            selectedSet.has(person) || matchesPerson(personIndex.find(person) ?? { name: person }, query),
          )
        : orderedPersons,
    [orderedPersons, query, selectedSet, personIndex],
  );

  const showAll = expanded || query !== "";
  const visiblePersons = showAll
    ? filteredPersons
    : filteredPersons.slice(0, COLLAPSED_LIMIT);
  const additionalCount = filteredPersons.length - COLLAPSED_LIMIT;

  const togglePerson = (person: string) => {
    if (selectedSet.has(person)) {
      onPersonsChange(selectedPersons.filter((entry) => entry !== person));
    } else {
      onPersonsChange([...selectedPersons, person]);
    }
  };

  const activeSortValue = `${sortBy}:${sortDirection}`;
  const selectedFolderCount = selectedFolders.length;
  const activeFilterCount = selectedFolderCount + selectedPersons.length + (faceStatuses?.length ?? 0);
  const activeStatuses = STATUS_FILTERS.filter((status) => faceStatuses?.includes(status.value));

  return (
    <section className={photoTools ? "filter-bar filter-bar--photos" : "filter-bar"}
      aria-label="Filter und Sortierung"
      onKeyDown={photoPanel && filtersOpen ? (event) => {
        if (event.key !== "Escape" || (event.target as Element).closest('[aria-modal="true"]')) return;
        if (!filtersPanel.current?.contains(event.target as Node) && event.target !== filtersToggle.current) return;
        event.preventDefault();
        event.stopPropagation();
        dismissFilters();
      } : undefined}>
      {photoSearch}
      <div className="filter-bar__controls">
        <div className="filter-bar__result" aria-live="polite">
          {resultsUnavailable ? <span>Treffer nicht geladen</span> : resultCount === null ? <span>Treffer werden ermittelt …</span> :
            totalCount !== null && totalCount !== resultCount
              ? <><strong>{resultCount.toLocaleString("de-DE")}</strong><span>von {countWithLabel(totalCount, resultSingular, resultNoun)}</span></>
              : <strong>{countWithLabel(resultCount, resultSingular, resultNoun)}</strong>}
        </div>

        <div className="filter-bar__actions">
          {actions}
          <button ref={filtersToggle} type="button" className="filter-bar__control filter-bar__toggle"
            data-help-anchor={photoPanel ? "photo-filters" : undefined}
            aria-label="Filter und Sortierung" aria-expanded={filtersOpen} aria-controls={filtersId}
            aria-description={activeFilterCount > 0 ? countWithLabel(activeFilterCount, "aktiver Filter", "aktive Filter") : undefined}
            onClick={() => setFiltersOpen((open) => !open)}>
            <span className="filter-bar__toggle-label">Filter und Sortierung</span>
            <span className="filter-bar__toggle-label--compact">Filter</span>
            {activeFilterCount > 0 && <b aria-hidden="true">{activeFilterCount}</b>}
          </button>
        </div>
      </div>

      <div ref={filtersPanel} id={filtersId} className="filter-bar__panel" data-open={filtersOpen}
        role={photoPanel ? "group" : undefined} aria-label={photoPanel ? "Filteroptionen" : undefined}
        hidden={photoPanel && !filtersOpen}>
        {photoPanel && <div className="filter-bar__panel-header">
          <strong>Filter und Sortierung</strong>
          <button type="button" className="filter-bar__control" onClick={dismissFilters}>Fertig</button>
        </div>}
        <div className="filter-bar__tools">
          <div className="filter-bar__tool-group">
            <div className="filter-bar__tool-group-controls">
              <button
                type="button"
                className={`filter-bar__control${
                  selectedFolderCount ? " filter-bar__control--active" : ""
                }`}
                onClick={onOpenFolderFilter}
                aria-haspopup="dialog"
              >
                <span className="folder-icon" aria-hidden="true" />
                Ordner
                {selectedFolderCount > 0 && <b>{selectedFolderCount}</b>}
              </button>
            </div>
          </div>

          <div className="filter-bar__tool-group">
            <div className="filter-bar__tool-group-controls">
              <select ref={sortControl}
                className="filter-bar__control filter-bar__select"
                aria-label="Sortierung"
                value={activeSortValue}
                onChange={(event) => {
                  const option = SORT_OPTIONS.find(
                    (entry) => entry.value === event.target.value,
                  );
                  if (option) onSortChange(option.sortBy, option.direction);
                }}
              >
                {SORT_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {photoTools}
          {children && (
            <details className="filter-bar__view">
              <summary className="filter-bar__control">Ansicht</summary>
              <div className="filter-bar__tool-group-controls">{children}</div>
            </details>
          )}
        </div>
        <div className="filter-bar__person-options">
          <div className="filter-bar__chips" role="group" aria-label="Nach Personen filtern">
            <span className="filter-bar__row-label">Personen</span>
            {orderedPersons.length > SEARCH_THRESHOLD && (
              <input
                className="filter-bar__search filter-bar__person-search"
                aria-label="Person suchen"
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Person suchen"
                type="search"
                value={search}
              />
            )}
            <button
              className={
                selectedPersons.length === 0
                  ? "person-filter__chip person-filter__chip--active"
                  : "person-filter__chip"
              }
              onClick={() => onPersonsChange([])}
              aria-pressed={selectedPersons.length === 0}
              aria-label="Alle Personen"
              type="button"
            >
              Alle
            </button>

            {visiblePersons.map((person) => {
              const names = chipNames(person);
              return (
              <button
                key={person}
                onClick={() => togglePerson(person)}
                aria-pressed={selectedSet.has(person)}
                className={`person-filter__chip${
                  selectedSet.has(person) ? " person-filter__chip--active" : ""
                }`}
                style={{ "--person-color": identityColor(person) } as React.CSSProperties}
                title={names.title}
                aria-label={names.title ? names.accessible : undefined}
                type="button"
              >
                {names.label}
              </button>
              );
            })}

            {!query && additionalCount > 0 && (
              <button
                className="person-filter__chip person-filter__chip--more"
                aria-expanded={expanded}
                onClick={() => setExpanded((open) => !open)}
                type="button"
              >
                {expanded ? "Weniger Personen" : `${additionalCount} weitere Personen`}
              </button>
            )}

            {query && filteredPersons.length === 0 && (
              <span className="filter-bar__hint">Keine Person passt zu „{search}“.</span>
            )}
            {(persons.includes(UNASSIGNED_FILTER_VALUE) || selectedSet.has(UNASSIGNED_FILTER_VALUE)) && <button
              className={`person-filter__chip${
                selectedSet.has(UNASSIGNED_FILTER_VALUE) ? " person-filter__chip--active" : ""
              }`}
              onClick={() => togglePerson(UNASSIGNED_FILTER_VALUE)}
              aria-pressed={selectedSet.has(UNASSIGNED_FILTER_VALUE)}
              title="Gesichter, die noch keiner Person zugeordnet sind"
              type="button"
            >
              {UNASSIGNED_FILTER_LABEL}
            </button>}
          </div>

          {faceStatuses && onFaceStatusesChange && (
            <details className="filter-bar__archive">
              <summary>Ausgesonderte Gesichter{faceStatuses.length > 0 && ` (${faceStatuses.length})`}</summary>
              <div className="filter-bar__categories" role="group" aria-label="Ausgesonderte Gesichter filtern">
                {STATUS_FILTERS.map((status) => {
                  const isActive = faceStatuses.includes(status.value);
                  return (
                    <button
                      key={status.value}
                      className={`person-filter__chip${
                        isActive ? " person-filter__chip--active" : ""
                      }`}
                      onClick={() =>
                        onFaceStatusesChange(
                          isActive
                            ? faceStatuses.filter((entry) => entry !== status.value)
                            : [...faceStatuses, status.value],
                        )
                      }
                      title={status.hint}
                      aria-pressed={isActive}
                      type="button"
                    >
                      {status.label}
                    </button>
                  );
                })}
              </div>
            </details>
          )}
        </div>
      </div>
      {(activeFilters || activeFilterCount > 0 || onResetFilters) && (
        <div className="library-active-filters" role="group" aria-label="Aktive Filter" onClick={(event) => {
          const trigger = (event.target as Element).closest<HTMLButtonElement>("button[data-remove-filter]");
          if (!trigger || document.activeElement !== trigger) return;
          const toggle = filtersToggle.current;
          const remaining = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("button[data-remove-filter]:not(.library-active-filters__action)"));
          const index = remaining.indexOf(trigger);
          const adjacent = index >= 0 ? remaining[index + 1] ?? remaining[index - 1] : undefined;
          const fallback = toggle?.getClientRects().length ? toggle : sortControl.current;
          (adjacent ?? fallback)?.focus({ preventScroll: true });
        }}>
          {activeFilters}
          {selectedFolders.map((folder) => <button key={folder} type="button" data-remove-filter title={folder}
            aria-label={`Ordnerfilter entfernen: ${folder}`} onClick={() => onRemoveFolder(folder)}>
            {pathBasename(folder)} <span aria-hidden="true">×</span>
          </button>)}
          {selectedPersons.map((person) => {
            const names = chipNames(person);
            const label = person === UNASSIGNED_FILTER_VALUE ? UNASSIGNED_FILTER_LABEL : names.label;
            const spoken = person === UNASSIGNED_FILTER_VALUE ? label : names.accessible;
            return <button key={person} type="button" data-remove-filter
              title={person !== UNASSIGNED_FILTER_VALUE ? names.title : undefined}
              onClick={() => togglePerson(person)} aria-label={`Personenfilter entfernen: ${spoken}`}>
              {label} <span aria-hidden="true">×</span>
            </button>;
          })}
          {activeStatuses.map((status) => <button key={status.value} type="button" data-remove-filter
            aria-label={`Statusfilter entfernen: ${status.label}`}
            onClick={() => onFaceStatusesChange?.(faceStatuses?.filter((entry) => entry !== status.value) ?? [])}>
            {status.label} <span aria-hidden="true">×</span>
          </button>)}
          {onResetFilters && <button type="button" data-remove-filter className="library-active-filters__action"
            onClick={onResetFilters}>Filter zurücksetzen</button>}
        </div>
      )}
    </section>
  );
};

export default LibraryFilterBar;
