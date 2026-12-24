import SearchField from "./SearchField";
import { useBoundedPanel } from "../layout/useBoundedPanel";
import { OptionGroup } from "./OptionGroup";
import ActionPopover from "./ActionPopover";
import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import "./LibraryFilterBar.css";
import { countWithLabel } from "../../utils/germanFormatting";
import { pathBasename } from "../../utils/pathDisplay";
import {
  comparePersons,
  matchesPerson,
  personAccessibleName,
  type PersonLike,
} from "../../utils/personNameCore";
import { usePersonStore } from "../../utils/personNames";
import { Icon } from "./Icon";
import { REVIEW_TERMS } from "./reviewTerms";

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

/** Bound the number of mounted rows in very large libraries. */
const PERSON_BATCH = 48;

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
  updatingPhotos?: boolean;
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
  photoSelectionActive?: boolean;
  actions?: React.ReactNode;
  photoTools?: React.ReactNode;
  quickFilters?: React.ReactNode;
  dateFilter?: React.ReactNode;
  activeFilters?: React.ReactNode;
  photoScopeFilterCount?: number;
  panelContext?: number;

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
  updatingPhotos,
  totalCount = null,
  resultNoun,
  resultSingular,
  resultsUnavailable = false,
  faceStatuses,
  onFaceStatusesChange,
  onResetFilters,
  photoSearch,
  photoSelectionActive = false,
  actions,
  photoTools,
  quickFilters,
  dateFilter,
  activeFilters,
  photoScopeFilterCount = 0,
  panelContext,
  children,
}) => {
  const [search, setSearch] = useState("");
  const [personLimit, setPersonLimit] = useState(PERSON_BATCH);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [rovingChip, setRovingChip] = useState("");
  const chipButtons = useRef(new Map<string, HTMLButtonElement>());
  const filtersId = useId();
  const filtersPanel = useRef<HTMLDivElement>(null);
  const filtersToggle = useRef<HTMLButtonElement>(null);
  const photoPanel = Boolean(photoSearch);
  useBoundedPanel(filtersOpen, filtersToggle, filtersPanel);

  useEffect(() => {
    setFiltersOpen(false);
  }, [panelContext, photoSelectionActive]);

  useEffect(() => {
    if (!filtersOpen) return;
    const dismissOutside = (event: Event) => {
      if (
        !(event.target instanceof Node) ||
        filtersPanel.current?.contains(event.target) ||
        filtersToggle.current?.contains(event.target) ||
        document.querySelector('[aria-modal="true"]')
      )
        return;
      setFiltersOpen(false);
    };
    document.addEventListener("pointerdown", dismissOutside);
    document.addEventListener("focusin", dismissOutside);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside);
      document.removeEventListener("focusin", dismissOutside);
    };
  }, [filtersOpen]);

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
    return {
      label,
      title: label !== name ? name : undefined,
      accessible: personAccessibleName(label, name),
    };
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
        ? orderedPersons.filter(
            (person) =>
              selectedSet.has(person) ||
              matchesPerson(personIndex.find(person) ?? { name: person }, query),
          )
        : orderedPersons,
    [orderedPersons, query, selectedSet, personIndex],
  );

  const visiblePersons = filteredPersons.slice(0, personLimit);
  const additionalCount = filteredPersons.length - visiblePersons.length;

  // The chip group is one tab stop: arrows, Home and End move between its chips. The search field and
  // the "weitere Personen" toggle stay ordinary tab stops. "" stands for the "Alle" chip.
  const showUnassignedChip =
    persons.includes(UNASSIGNED_FILTER_VALUE) || selectedSet.has(UNASSIGNED_FILTER_VALUE);
  const chipOrder = [
    "",
    ...(showUnassignedChip ? [UNASSIGNED_FILTER_VALUE] : []),
    ...visiblePersons,
  ];
  const chipStop = chipOrder.includes(rovingChip)
    ? rovingChip
    : selectedPersons.length
      ? (chipOrder.find((name) => name && selectedSet.has(name)) ?? "")
      : "";
  const chipRef = (name: string) => (element: HTMLButtonElement | null) => {
    if (element) chipButtons.current.set(name, element);
    else chipButtons.current.delete(name);
  };
  const moveChipFocus = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const current = chipOrder.findIndex(
      (name) => chipButtons.current.get(name) === (event.target as Element),
    );
    if (current < 0) return;
    const last = chipOrder.length - 1;
    const next =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? Math.min(last, current + 1)
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? Math.max(0, current - 1)
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? last
              : -1;
    if (next < 0) return;
    event.preventDefault();
    setRovingChip(chipOrder[next]);
    chipButtons.current.get(chipOrder[next])?.focus();
  };

  const togglePerson = (person: string) => {
    if (selectedSet.has(person)) {
      onPersonsChange(selectedPersons.filter((entry) => entry !== person));
    } else {
      onPersonsChange([...selectedPersons, person]);
    }
  };

  const activeSortValue = `${sortBy}:${sortDirection}`;
  const selectedFolderCount = selectedFolders.length;
  const activeFilterCount =
    selectedFolderCount +
    selectedPersons.length +
    (faceStatuses?.length ?? 0) +
    photoScopeFilterCount;
  const activeStatuses = STATUS_FILTERS.filter((status) => faceStatuses?.includes(status.value));

  const result = (
    <div className="filter-bar__result" aria-live="polite">
      {resultsUnavailable ? (
        <span>Treffer nicht geladen</span>
      ) : photoPanel && resultCount === null ? (
        <span>
          <span aria-hidden="true">Lädt …</span>
          <span className="filter-bar__loading-description">
            {updatingPhotos ? "Bilder werden aktualisiert …" : "Treffer werden ermittelt …"}
          </span>
        </span>
      ) : resultCount === null ? (
        <span>Treffer werden ermittelt …</span>
      ) : totalCount !== null && totalCount !== resultCount ? (
        <>
          <strong>{resultCount.toLocaleString("de-DE")}</strong>
          <span>von {countWithLabel(totalCount, resultSingular, resultNoun)}</span>
        </>
      ) : (
        <strong>{countWithLabel(resultCount, resultSingular, resultNoun)}</strong>
      )}
    </div>
  );
  const selectedFilters = (activeFilters || activeFilterCount > 0 || onResetFilters) && (
    <div
      className="library-active-filters"
      role="group"
      aria-label="Aktive Filter"
      onClick={(event) => {
        const trigger = (event.target as Element).closest<HTMLButtonElement>(
          "button[data-remove-filter]",
        );
        if (!trigger || document.activeElement !== trigger) return;
        const toggle = filtersToggle.current;
        const remaining = Array.from(
          event.currentTarget.querySelectorAll<HTMLButtonElement>(
            "button[data-remove-filter]:not(.library-active-filters__action)",
          ),
        );
        const index = remaining.indexOf(trigger);
        const adjacent = index >= 0 ? (remaining[index + 1] ?? remaining[index - 1]) : undefined;
        (adjacent ?? toggle)?.focus({ preventScroll: true });
      }}
    >
      {activeFilters}
      {selectedFolders.map((folder) => (
        <button
          key={folder}
          type="button"
          data-remove-filter
          title={folder}
          aria-label={`Ordnerfilter entfernen: ${folder}`}
          onClick={() => onRemoveFolder(folder)}
        >
          {pathBasename(folder)} <span aria-hidden="true">×</span>
        </button>
      ))}
      {selectedPersons.map((person) => {
        const names = chipNames(person);
        const label = person === UNASSIGNED_FILTER_VALUE ? UNASSIGNED_FILTER_LABEL : names.label;
        const spoken = person === UNASSIGNED_FILTER_VALUE ? label : names.accessible;
        return (
          <button
            key={person}
            type="button"
            data-remove-filter
            title={person !== UNASSIGNED_FILTER_VALUE ? names.title : undefined}
            onClick={() => togglePerson(person)}
            aria-label={`Personenfilter entfernen: ${spoken}`}
          >
            {label} <span aria-hidden="true">×</span>
          </button>
        );
      })}
      {activeStatuses.map((status) => (
        <button
          key={status.value}
          type="button"
          data-remove-filter
          aria-label={`Statusfilter entfernen: ${status.label}`}
          onClick={() =>
            onFaceStatusesChange?.(faceStatuses?.filter((entry) => entry !== status.value) ?? [])
          }
        >
          {status.label} <span aria-hidden="true">×</span>
        </button>
      ))}
      {onResetFilters && (
        <button
          type="button"
          data-remove-filter
          className="library-active-filters__action"
          onClick={onResetFilters}
        >
          Filter zurücksetzen
        </button>
      )}
    </div>
  );
  const sortOptions = (
    <OptionGroup
      label="Sortierung"
      options={SORT_OPTIONS}
      value={activeSortValue}
      onChange={(value) => {
        const option = SORT_OPTIONS.find((entry) => entry.value === value);
        if (option) onSortChange(option.sortBy, option.direction);
      }}
    />
  );
  const filterToggle = (
    <button
      ref={filtersToggle}
      type="button"
      className="filter-bar__control filter-bar__toggle"
      title="Filter (Strg+Umschalt+F)"
      aria-keyshortcuts="Control+Shift+F"
      data-help-anchor={photoPanel ? "photo-filters" : undefined}
      aria-label="Filter"
      aria-expanded={filtersOpen}
      aria-controls={filtersId}
      aria-description={
        activeFilterCount > 0
          ? countWithLabel(activeFilterCount, "aktiver Filter", "aktive Filter")
          : undefined
      }
      onClick={() => setFiltersOpen((open) => !open)}
    >
      <Icon name="filter" />
      <span className="filter-bar__toggle-label">Filter</span>
      <span className="filter-bar__toggle-label--compact">Filter</span>
      {activeFilterCount > 0 && <b aria-hidden="true">{activeFilterCount}</b>}
    </button>
  );

  return (
    <section
      className={photoPanel ? "filter-bar filter-bar--photos" : "filter-bar filter-bar--files"}
      aria-label="Suche und Filter"
      hidden={photoPanel && photoSelectionActive}
      onKeyDown={
        filtersOpen
          ? (event) => {
              if (
                event.key !== "Escape" ||
                !filtersToggle.current?.getClientRects().length ||
                (event.target as Element).closest('[aria-modal="true"]')
              )
                return;
              if (
                !filtersPanel.current?.contains(event.target as Node) &&
                event.target !== filtersToggle.current
              )
                return;
              event.preventDefault();
              event.stopPropagation();
              dismissFilters();
            }
          : undefined
      }
    >
      {photoSearch}
      {photoPanel ? (
        filterToggle
      ) : (
        <div className="filter-bar__actions">
          {filterToggle}
          {result}
        </div>
      )}

      {/* The first Tab after opening the filter reaches its close button. */}
      <div
        ref={filtersPanel}
        id={filtersId}
        className="filter-bar__panel"
        data-open={filtersOpen}
        role="group"
        aria-label="Filteroptionen"
        hidden={!filtersOpen}
      >
        <div className="filter-bar__panel-header">
          <strong>
            Filter{activeFilterCount > 0 && <span> · {activeFilterCount} aktiv</span>}
          </strong>
          <button type="button" className="filter-bar__control" onClick={dismissFilters}>
            Schließen
          </button>
        </div>
        {dateFilter}
        <div className="filter-bar__tools">
          <button
            type="button"
            className={`filter-bar__control${selectedFolderCount ? " filter-bar__control--active" : ""}`}
            onClick={onOpenFolderFilter}
            aria-haspopup="dialog"
            title="Nach Speicherort filtern"
          >
            <Icon name="folder" />
            Ordner
            {selectedFolderCount > 0 && <b>{selectedFolderCount}</b>}
          </button>
          {photoTools}
        </div>
        <div className="filter-bar__person-options">
          <div
            className="filter-bar__chips"
            role="group"
            aria-label="Nach Personen filtern"
            onKeyDown={moveChipFocus}
            onFocus={(event) => {
              const name = chipOrder.find(
                (entry) => chipButtons.current.get(entry) === (event.target as Element),
              );
              if (name !== undefined) setRovingChip(name);
            }}
          >
            <div className="filter-person-heading">
              <span className="filter-bar__row-label">Personen</span>
              {selectedPersons.length > 0 && (
                <span>
                  {selectedPersons.length === 1
                    ? "1 gewählt"
                    : `Alle ${selectedPersons.length} auf einem Foto`}
                </span>
              )}
            </div>
            {orderedPersons.length > 4 && (
              <SearchField
                className="filter-bar__person-search"
                label="Person suchen"
                clearLabel="Personensuche leeren"
                onChange={(value) => {
                  setPersonLimit(PERSON_BATCH);
                  setSearch(value);
                }}
                value={search}
              />
            )}
            <div className="filter-person-list">
              <button
                ref={chipRef("")}
                tabIndex={chipStop === "" ? 0 : -1}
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

              {showUnassignedChip && (
                <button
                  ref={chipRef(UNASSIGNED_FILTER_VALUE)}
                  tabIndex={chipStop === UNASSIGNED_FILTER_VALUE ? 0 : -1}
                  className={`person-filter__chip${
                    selectedSet.has(UNASSIGNED_FILTER_VALUE) ? " person-filter__chip--active" : ""
                  }`}
                  onClick={() => togglePerson(UNASSIGNED_FILTER_VALUE)}
                  aria-pressed={selectedSet.has(UNASSIGNED_FILTER_VALUE)}
                  title="Gesichter, die noch keiner Person zugeordnet sind"
                  type="button"
                >
                  {UNASSIGNED_FILTER_LABEL}
                </button>
              )}
              {visiblePersons.map((person) => {
                const names = chipNames(person);
                return (
                  <button
                    key={person}
                    ref={chipRef(person)}
                    tabIndex={chipStop === person ? 0 : -1}
                    onClick={() => togglePerson(person)}
                    aria-pressed={selectedSet.has(person)}
                    className={`person-filter__chip${
                      selectedSet.has(person) ? " person-filter__chip--active" : ""
                    }`}
                    title={names.title}
                    aria-label={names.title ? names.accessible : undefined}
                    type="button"
                  >
                    {names.label}
                  </button>
                );
              })}

              {additionalCount > 0 && (
                <button
                  className="person-filter__chip person-filter__chip--more"
                  onClick={() => setPersonLimit((limit) => limit + PERSON_BATCH)}
                  type="button"
                >
                  {Math.min(additionalCount, PERSON_BATCH)} weitere anzeigen
                </button>
              )}

              {query && filteredPersons.length === 0 && (
                <span className="filter-bar__hint">Keine Person passt zu „{search}“.</span>
              )}
            </div>
          </div>

          {faceStatuses && onFaceStatusesChange && (
            <div className="filter-bar__archive">
              <span className="filter-bar__row-label">
                {REVIEW_TERMS.archivedFaces.label}
                {faceStatuses.length > 0 && ` (${faceStatuses.length})`}
              </span>
              <div
                className="filter-bar__categories"
                role="group"
                aria-label={`${REVIEW_TERMS.archivedFaces.label} filtern`}
              >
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
            </div>
          )}
        </div>
      </div>
      {photoPanel ? (
        <>
          <div
            className="filter-bar__browse-actions"
            role="group"
            aria-label="Gesichtsmarkierungen, Albumfilter, Favoriten, Ansicht und Auswahl"
          >
            {quickFilters}
            <ActionPopover label="Ansicht" icon="grid" closeOnAction={false}>
              {sortOptions}
              {children}
            </ActionPopover>
            {actions}
          </div>
          <div className="filter-bar__matching">
            {result}
            {selectedFilters}
          </div>
        </>
      ) : (
        <>
          <ActionPopover
            label="Sortierung"
            triggerText={SORT_OPTIONS.find(({ value }) => value === activeSortValue)?.label}
          >
            {sortOptions}
          </ActionPopover>
          {selectedFilters}
        </>
      )}
    </section>
  );
};

export default LibraryFilterBar;
