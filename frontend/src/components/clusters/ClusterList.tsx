import ReviewPlaceholder from "./ReviewPlaceholder";
import SearchField from "../shared/SearchField";
import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";

import { ClusterSummary, FaceReviewGroupSummary, faceCropUrl } from "../../utils/api";
import { countWithLabel, formatCount } from "../../utils/germanFormatting";
import { comparePersons, matchesPerson, personAccessibleName } from "../../utils/personNameCore";
import { usePersonStore } from "../../utils/personNames";
import {
  initialPersonClusterRange,
  personRangeAroundActive,
} from "../../utils/personClusterWindow";
import { extendRangeDown, extendRangeUp, type SectionRange } from "../../utils/sectionWindow";
import {
  groupNumberLabel,
  groupTitle,
  OPEN_GROUP_SIZES,
  OPEN_GROUP_SORTS,
  type OpenGroupSize,
  type OpenGroupSort,
} from "./openGroupFilters";
import {
  groupLimitText,
  groupSelectionBlock,
  planGroupSelection,
  selectGroupsLabel,
} from "./groupSelectionLimits";
import ActionPopover from "../shared/ActionPopover";
import "./cluster-list.css";

const UNKNOWN_PERSON_LABEL = "Noch zu prüfen";
const REVIEW_GROUP_LABELS: Record<string, string> = {
  unknown_person: "Unbekannte Personen",
  not_face: "Fehlerkennungen",
};
const LIST_BATCH_SIZE = 100;
export { MAX_GROUP_SELECTION } from "./groupSelectionLimits";

export interface ArchiveSectionSummary {
  key: string;
  label: string;
  faceCount: number;
  representativeFaceId?: number;
}

interface ClusterListProps {
  mode: "open" | "people" | "archive";
  clusters: ClusterSummary[];
  newFaceCounts?: Record<string, number>;
  reviewGroups: FaceReviewGroupSummary[];
  selected: number | null;
  selectedReviewGroupKey?: string | null;
  highlightedClusterId?: number | null;
  onSelect: (id: number) => void;
  onSelectReviewGroup: (groupKey: string) => void;
  /** Sub-groups of the selected archive group, mirroring the cluster lists. */
  archiveSections?: ArchiveSectionSummary[];
  activeArchiveSectionKey?: string | null;
  onSelectArchiveSection?: (sectionKey: string) => void;
  searchTerm: string;
  onSearch: (value: string) => void;
  searchAction?: React.ReactNode;
  importFilter?: React.ReactNode;
  importFiltered?: boolean;
  isLoading: boolean;
  ready: boolean;
  archiveLoading: boolean;
  archiveReady: boolean;
  archiveError: string;
  onRetryArchive?: () => void;
  /** „Ohne Namen“: search, source, size and order are applied by the page to `clusters`. */
  openSort?: OpenGroupSort;
  onOpenSort?: (sort: OpenGroupSort) => void;
  openSize?: OpenGroupSize;
  onOpenSize?: (size: OpenGroupSize) => void;
  /** Open groups before the search and size filters. */
  openTotal?: number;
  /** Person proposed for an open group, shown below its label. */
  suggestedNames?: ReadonlyMap<number, string>;
  /** Groups chosen for one shared action, and their faces. */
  groupSelection?: ReadonlySet<number>;
  groupSelectionFaces?: number;
  onToggleGroup?: (clusterId: number) => void;
  groupSelecting?: boolean;
  onToggleGroupMode?: () => void;
  onSelectGroups?: (clusterIds: number[], selected: boolean) => void;
  selectionPanel?: React.ReactNode;
}

/** True while the background pass is still placing a temporary group. */
export const isPlacementPending = (cluster: ClusterSummary) => cluster.placement_pending === true;

const scrollParent = (node: HTMLElement | null): HTMLElement | null => {
  for (let el = node?.parentElement ?? null; el; el = el.parentElement) {
    const overflow = getComputedStyle(el).overflowY;
    if (overflow === "auto" || overflow === "scroll") return el;
  }
  return null;
};

interface PersonClusterWindowProps {
  clusters: ClusterSummary[];
  selected: number | null;
  renderCard: (cluster: ClusterSummary) => React.ReactNode;
}

/** Renders only a bounded window of a person's subgroups, around the selected one. */
const PersonClusterWindow: React.FC<PersonClusterWindowProps> = ({
  clusters,
  selected,
  renderCard,
}) => {
  const total = clusters.length;
  const [stored, setStored] = useState<SectionRange>(() => initialPersonClusterRange(total));
  const activeIndex =
    selected === null ? -1 : clusters.findIndex((cluster) => cluster.cluster_id === selected);
  // Derived during render so the selected card is never missing, even for one frame.
  const range = useMemo(
    () => personRangeAroundActive(stored, total, activeIndex),
    [stored, total, activeIndex],
  );
  useEffect(() => {
    if (range.start !== stored.start || range.end !== stored.end) setStored(range);
  }, [range, stored]);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const anchor = useRef<{ id: number; top: number } | null>(null);
  const topRef = useRef<HTMLButtonElement | null>(null);
  const bottomRef = useRef<HTMLButtonElement | null>(null);
  const extendUp = () => {
    const first = rootRef.current?.querySelector<HTMLElement>("[data-cluster-id]");
    anchor.current = first
      ? { id: Number(first.dataset.clusterId), top: first.getBoundingClientRect().top }
      : null;
    setStored(extendRangeUp(range, total));
  };
  const extendDown = () => setStored(extendRangeDown(range, total));
  // Keep the card under the pointer in place when cards appear above it.
  useLayoutEffect(() => {
    const saved = anchor.current;
    anchor.current = null;
    if (!saved) return;
    const node = rootRef.current?.querySelector<HTMLElement>(`[data-cluster-id="${saved.id}"]`);
    const scroller = scrollParent(node ?? null);
    if (node && scroller) scroller.scrollTop += node.getBoundingClientRect().top - saved.top;
  }, [range.start]);

  const upVisible = range.start > 0;
  const downVisible = range.end < total;
  useEffect(() => {
    if (typeof IntersectionObserver !== "function") return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          if (entry.target === topRef.current) extendUp();
          else if (entry.target === bottomRef.current) extendDown();
        }
      },
      { rootMargin: "200px 0px" },
    );
    if (topRef.current) observer.observe(topRef.current);
    if (bottomRef.current) observer.observe(bottomRef.current);
    return () => observer.disconnect();
  }, [range.start, range.end, total, upVisible, downVisible]);

  return (
    <div className="cluster-person-tree__clusters" role="group" ref={rootRef}>
      {upVisible && (
        <button className="cluster-nav-load-more" type="button" ref={topRef} onClick={extendUp}>
          Frühere Gruppen anzeigen
        </button>
      )}
      {clusters.slice(range.start, range.end).map((cluster) => renderCard(cluster))}
      {downVisible && (
        <button
          className="cluster-nav-load-more"
          type="button"
          ref={bottomRef}
          onClick={extendDown}
        >
          Weitere {Math.min(total - range.end, 25)} Gruppen anzeigen
        </button>
      )}
    </div>
  );
};

const ClusterList: React.FC<ClusterListProps> = ({
  mode,
  clusters,
  newFaceCounts,
  reviewGroups,
  selected,
  selectedReviewGroupKey = null,
  highlightedClusterId = null,
  onSelect,
  onSelectReviewGroup,
  archiveSections = [],
  activeArchiveSectionKey = null,
  onSelectArchiveSection,
  searchTerm,
  onSearch,
  searchAction,
  importFilter,
  importFiltered,
  isLoading,
  ready,
  archiveLoading,
  archiveReady,
  archiveError,
  onRetryArchive,
  openSort = "default",
  onOpenSort,
  openSize = "all",
  onOpenSize,
  openTotal,
  suggestedNames,
  groupSelection,
  groupSelectionFaces = 0,
  onToggleGroup,
  groupSelecting = false,
  onToggleGroupMode,
  onSelectGroups,
  selectionPanel,
}) => {
  const safeClusters = Array.isArray(clusters) ? clusters : [];
  const rowDescriptionPrefix = useId();
  const clusterRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const openQueue = useRef<HTMLDivElement>(null);
  const openPageDirection = useRef<"earlier" | "later">();
  const [openSectionKey, setOpenSectionKey] = useState<string | null>(null);
  const [expandedPersonNames, setExpandedPersonNames] = useState<Record<string, boolean>>({});
  const [openPage, setOpenPage] = useState(0);
  const [visiblePersonCount, setVisiblePersonCount] = useState(LIST_BATCH_SIZE);

  const selectedGroupName = useMemo(() => {
    if (selected === null) return null;
    const selectedCluster = safeClusters.find((cluster) => cluster.cluster_id === selected);
    return selectedCluster?.person_name?.trim() || UNKNOWN_PERSON_LABEL;
  }, [safeClusters, selected]);

  useEffect(() => {
    if (highlightedClusterId === null) return;
    const clusterNode = clusterRefs.current[highlightedClusterId];
    if (!clusterNode) return;
    clusterNode.scrollIntoView({
      behavior: "smooth",
      block: "center",
      inline: "nearest",
    });
  }, [highlightedClusterId, safeClusters]);

  // Keep the group of the selected cluster expanded so the active card stays
  // visible in the sidebar (people mode collapses persons by default).
  useEffect(() => {
    if (mode !== "people" || selected === null) return;
    const activeCluster = safeClusters.find((cluster) => cluster.cluster_id === selected);
    const personName = activeCluster?.person_name?.trim();
    if (!personName) return;
    setExpandedPersonNames((current) =>
      current[personName] ? current : { ...current, [personName]: true },
    );
  }, [mode, selected, safeClusters]);

  const normalizedSearch = searchTerm.trim().toLocaleLowerCase("de");
  const activeOpenIndex =
    mode === "open" && selected !== null
      ? safeClusters.findIndex((cluster) => cluster.cluster_id === selected)
      : -1;
  const activeOpenPage =
    activeOpenIndex < 0 ? undefined : Math.floor(activeOpenIndex / LIST_BATCH_SIZE);
  const lastOpenPage = Math.max(0, Math.ceil(safeClusters.length / LIST_BATCH_SIZE) - 1);
  const openPageIndex = Math.min(openPage, lastOpenPage);
  const openStart = openPageIndex * LIST_BATCH_SIZE;
  const openEnd = Math.min(openStart + LIST_BATCH_SIZE, safeClusters.length);

  // A continuation or deep link may target a far-away group. Show its page
  // without mounting (and requesting portraits for) every preceding group.
  useLayoutEffect(() => {
    if (mode === "open") setOpenPage(activeOpenPage ?? 0);
  }, [activeOpenPage, mode, normalizedSearch, openSort, openSize, importFiltered]);

  useLayoutEffect(() => {
    if (mode !== "open" || isLoading) return;
    const queue = openQueue.current;
    if (!queue) return;
    const direction = openPageDirection.current;
    openPageDirection.current = undefined;
    if (direction) {
      const rows = queue.querySelectorAll<HTMLElement>(
        ".cluster-open-row :is(button, input:not(:disabled))",
      );
      const target = direction === "later" ? rows[0] : rows[rows.length - 1];
      target?.focus({ preventScroll: true });
      target?.scrollIntoView({ block: "nearest", inline: "nearest" });
      return;
    }
    if (selected === null || openPageIndex !== activeOpenPage) return;
    const active = clusterRefs.current[selected];
    if (!active?.getClientRects().length) return;
    const rowBounds = active.getBoundingClientRect();
    const queueBounds = queue.getBoundingClientRect();
    if (rowBounds.top < queueBounds.top) queue.scrollTop += rowBounds.top - queueBounds.top;
    else if (rowBounds.bottom > queueBounds.bottom)
      queue.scrollTop += rowBounds.bottom - queueBounds.bottom;
  }, [activeOpenIndex, activeOpenPage, isLoading, mode, openPageIndex, selected]);

  const matchesSearch = (value: string) => {
    if (!normalizedSearch) return true;
    const normalizedValue = value.toLocaleLowerCase("de");
    return normalizedValue.includes(normalizedSearch);
  };

  const { index: personIndex } = usePersonStore();
  const personInfo = (name: string) => personIndex.find(name) ?? { name, label: name };
  const matchesPersonSearch = (name: string) =>
    !normalizedSearch || matchesPerson(personInfo(name), searchTerm);

  const personClusterMap = safeClusters.reduce(
    (groups, cluster) => {
      const personName = (cluster.person_name || "").trim();
      if (!personName) {
        return groups;
      }
      if (!groups[personName]) {
        groups[personName] = [];
      }
      groups[personName].push(cluster);
      return groups;
    },
    {} as Record<string, ClusterSummary[]>,
  );

  // The group shown in the detail pane stays listed even when the search filter does not match it
  // (for example the next group that opens after an assignment), so list and pane never disagree.
  const personEntries = Object.keys(personClusterMap)
    .sort((a, b) => comparePersons(personInfo(a), personInfo(b)))
    .map((personName) => ({
      personName,
      faceCount: personClusterMap[personName].reduce((sum, cluster) => sum + cluster.face_count, 0),
      clusters: personClusterMap[personName].filter((cluster) => {
        const clusterLabel = `Gruppe ${cluster.cluster_id}`;
        const customClusterLabel = cluster.cluster_label?.trim() || "";
        return (
          cluster.cluster_id === selected ||
          matchesPersonSearch(personName) ||
          matchesSearch(clusterLabel) ||
          matchesSearch(String(cluster.cluster_id)) ||
          (customClusterLabel ? matchesSearch(customClusterLabel) : false)
        );
      }),
    }))
    .filter((entry) => entry.clusters.length > 0);

  const allReviewEntries = reviewGroups
    .filter((group) => group.group_key !== "unassigned")
    .map((group) => ({
      ...group,
      sectionLabel: REVIEW_GROUP_LABELS[group.group_key] || group.label,
    }));
  const matchingArchiveSections = archiveSections.filter((section) => matchesSearch(section.label));

  useEffect(() => {
    setVisiblePersonCount(LIST_BATCH_SIZE);
  }, [mode, normalizedSearch]);

  const personSectionClusterCount = personEntries.reduce(
    (sum, entry) => sum + entry.clusters.length,
    0,
  );
  const personSectionFaceCount = personEntries.reduce((sum, entry) => sum + entry.faceCount, 0);
  useEffect(() => {
    if (mode === "open") {
      setOpenSectionKey("unknown");
      return;
    }
    if (mode === "people") {
      setOpenSectionKey("persons");
      return;
    }
    if (mode === "archive") {
      setOpenSectionKey(selectedReviewGroupKey || "unknown_person");
    }
  }, [mode, selectedReviewGroupKey]);

  useEffect(() => {
    if (selectedGroupName && selectedGroupName !== UNKNOWN_PERSON_LABEL) {
      setExpandedPersonNames((current) =>
        current[selectedGroupName] ? current : { ...current, [selectedGroupName]: true },
      );
    }
  }, [selectedGroupName]);

  const personEntryKey = personEntries.map((entry) => entry.personName).join("\u0000");
  const personEntryNames = useMemo(
    () => (personEntryKey ? personEntryKey.split("\u0000") : []),
    [personEntryKey],
  );
  useEffect(() => {
    if (openSectionKey !== "persons") {
      return;
    }
    // `personEntries` is a new array on every render; a state update must keep its
    // identity when nothing changes, or this effect re-triggers itself endlessly.
    if (personEntryNames.length === 0) {
      setExpandedPersonNames((current) => (Object.keys(current).length ? {} : current));
      return;
    }

    setExpandedPersonNames((current) => {
      const visiblePersonNames = new Set(personEntryNames);
      const keptEntries = Object.entries(current).filter(([personName]) =>
        visiblePersonNames.has(personName),
      );
      const removedHiddenPerson = keptEntries.length !== Object.entries(current).length;
      if (keptEntries.some(([, isExpanded]) => isExpanded)) {
        return removedHiddenPerson ? Object.fromEntries(keptEntries) : current;
      }
      return { ...Object.fromEntries(keptEntries), [personEntryNames[0]]: true };
    });
  }, [openSectionKey, personEntryNames]);

  const renderClusterCard = (cluster: ClusterSummary) => {
    const isSelected = selected === cluster.cluster_id;
    // Groups without an own name are titled by their size; the internal number is only a tooltip.
    const ownLabel = cluster.cluster_label?.trim();
    const displayLabel = groupTitle(cluster);
    const portrait =
      mode === "open" && cluster.representative_face_id != null
        ? faceCropUrl(cluster.representative_face_id)
        : undefined;
    const suggested = mode === "open" ? suggestedNames?.get(cluster.cluster_id) : undefined;
    const faceCountLabel = countWithLabel(cluster.face_count, "Gesicht", "Gesichter");
    const visibleLabel = mode === "open" && !ownLabel ? faceCountLabel : displayLabel;
    const details = [
      ownLabel && faceCountLabel,
      newFaceCounts?.[cluster.cluster_id] &&
        `${formatCount(newFaceCounts[cluster.cluster_id])} neu`,
      suggested && `Vorschlag: ${personInfo(suggested).label ?? suggested}`,
      isPlacementPending(cluster) && "Wird einsortiert …",
    ]
      .filter(Boolean)
      .join(" · ");
    const portraitClass = portrait ? " cluster-list-row--with-portrait" : "";
    const descriptionId = details ? `${rowDescriptionPrefix}-${cluster.cluster_id}` : undefined;
    const content = (
      <>
        {portrait && (
          <img
            alt=""
            className="cluster-list-row__portrait"
            decoding="async"
            height={32}
            loading="lazy"
            src={portrait}
            width={32}
          />
        )}
        <span className="cluster-list-row__text">
          <strong>{visibleLabel}</strong>
          {details && <small id={descriptionId}>{details}</small>}
        </span>
      </>
    );
    if (mode === "open" && groupSelecting && onToggleGroup) {
      const checked = groupSelection?.has(cluster.cluster_id) ?? false;
      const blocked = checked
        ? null
        : groupSelectionBlock(cluster.face_count, groupSelection?.size ?? 0, groupSelectionFaces);
      return (
        <div
          key={cluster.cluster_id}
          className="cluster-open-row"
          data-cluster-id={cluster.cluster_id}
          data-checked={checked || undefined}
        >
          <label
            className="cluster-open-row__check"
            title={blocked ? groupLimitText(blocked) : undefined}
          >
            <input
              type="checkbox"
              checked={checked}
              disabled={blocked !== null}
              aria-label={`${displayLabel} für eine gemeinsame Aktion auswählen`}
              aria-describedby={descriptionId}
              onChange={() => onToggleGroup(cluster.cluster_id)}
            />
            <span className={`cluster-list-row--open${portraitClass}`}>{content}</span>
          </label>
        </div>
      );
    }
    const card = (
      <button
        key={cluster.cluster_id}
        type="button"
        data-cluster-id={cluster.cluster_id}
        className={`cluster-person-browser__cluster-card${mode === "open" ? " cluster-list-row--open" : ""}${portraitClass}`}
        ref={(node) => {
          clusterRefs.current[cluster.cluster_id] = node;
        }}
        aria-pressed={isSelected}
        aria-label={
          visibleLabel === displayLabel
            ? undefined
            : [displayLabel, details].filter(Boolean).join(" ")
        }
        title={ownLabel ? undefined : groupNumberLabel(cluster.cluster_id)}
        onClick={() => onSelect(cluster.cluster_id)}
      >
        {content}
      </button>
    );
    return mode !== "open" ? (
      card
    ) : (
      <div
        key={cluster.cluster_id}
        className="cluster-open-row"
        data-cluster-id={cluster.cluster_id}
      >
        {card}
      </div>
    );
  };

  const renderCountSummary = (clusterCount: number, faceCount: number) => (
    <div className="cluster-nav-detail-title__meta">
      <span>{countWithLabel(clusterCount, "Gesichtsgruppe", "Gesichtsgruppen")}</span>
      <span>{countWithLabel(faceCount, "Gesicht", "Gesichter")}</span>
    </div>
  );

  const openFilters = (onOpenSort || onOpenSize) && (
    <div className="cluster-open-filters">
      {onOpenSize && (
        <label>
          <span>Größe</span>
          <select
            value={openSize}
            title={OPEN_GROUP_SIZES.find((option) => option.value === openSize)?.label}
            onChange={(event) => onOpenSize(event.currentTarget.value as OpenGroupSize)}
          >
            {OPEN_GROUP_SIZES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      )}
      {onOpenSort && (
        <label>
          <span>Reihenfolge</span>
          <select
            value={openSort}
            onChange={(event) => onOpenSort(event.currentTarget.value as OpenGroupSort)}
          >
            {OPEN_GROUP_SORTS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  );
  const selectGroups =
    mode === "open" &&
    groupSelecting &&
    onSelectGroups &&
    safeClusters.length > 0 &&
    (() => {
      const visibleIds = safeClusters.map((cluster) => cluster.cluster_id);
      const chosen = groupSelection ?? new Set<number>();
      const allChosen = visibleIds.every((id) => chosen.has(id));
      // Both limits of one action apply while choosing; the label says how many groups it takes.
      const plan = planGroupSelection(safeClusters, chosen, groupSelectionFaces);
      return (
        <button
          type="button"
          className="cluster-selection-status__link"
          disabled={!allChosen && plan.add.length === 0}
          title={!allChosen && plan.limitedBy ? groupLimitText(plan.limitedBy) : undefined}
          // The page applies the same plan to all visible groups, so it can name the limit that stopped it.
          onClick={() => onSelectGroups(visibleIds, !allChosen)}
        >
          {allChosen ? "Treffer abwählen" : selectGroupsLabel(visibleIds.length, plan, chosen.size)}
        </button>
      );
    })();

  const filterAction =
    mode === "open"
      ? openFilters || importFilter || searchAction
      : mode === "archive" && searchAction;
  const filterCount =
    mode === "open" ? Number(openSize !== "all") + Number(Boolean(importFiltered)) : 0;
  const hasFilterAction = filterAction || searchAction;
  const archiveCategories = mode === "archive" && (
    <div
      className="cluster-nav-overview cluster-nav-overview--archive"
      role="group"
      aria-label="Archivkategorien"
    >
      {allReviewEntries.map((group) => (
        <button
          key={group.group_key}
          type="button"
          aria-pressed={openSectionKey === group.group_key}
          className={`cluster-nav-overview__item${openSectionKey === group.group_key ? " cluster-nav-overview__item--active" : ""}`}
          onClick={() => {
            setOpenSectionKey(group.group_key);
            onSelectReviewGroup(group.group_key);
          }}
        >
          <span>{group.sectionLabel}</span>
          <span
            className="cluster-archive-row__count"
            aria-label={countWithLabel(group.face_count, "Gesicht", "Gesichter")}
          >
            {formatCount(group.face_count)}
          </span>
        </button>
      ))}
    </div>
  );

  const search = (
    <section className="cluster-nav-search">
      <div
        className={`cluster-nav-search__row${hasFilterAction ? " cluster-nav-search__row--with-action" : ""}`}
      >
        <SearchField
          pageSearch
          className="cluster-nav-search__field"
          inputClassName="cluster-nav-search__input"
          label={mode === "people" ? "Person suchen" : "Gesichtsgruppe suchen"}
          value={searchTerm}
          onChange={onSearch}
          placeholder={mode === "people" ? "Person suchen" : "Gruppe suchen"}
        />
        {filterAction ? (
          <ActionPopover label={filterCount ? `Filter (${filterCount})` : "Filter"} keepMounted>
            <div className="cluster-queue-filters">
              {mode === "open" && importFilter}
              {mode === "open" && openFilters}
              {searchAction}
            </div>
          </ActionPopover>
        ) : (
          searchAction
        )}
      </div>

      {ready && (
        <div className="cluster-nav-search__meta">
          {mode === "open" && (
            <span>
              {countWithLabel(safeClusters.length, "Gruppe", "Gruppen")}
              {openTotal !== undefined &&
                openTotal > safeClusters.length &&
                ` von ${formatCount(openTotal)}`}{" "}
            </span>
          )}

          {mode === "open" && openSize !== "all" && onOpenSize && (
            <button
              type="button"
              className="cluster-size-filter"
              aria-label="Größenfilter aufheben"
              onClick={() => onOpenSize("all")}
            >
              {OPEN_GROUP_SIZES.find((option) => option.value === openSize)?.label} ×
            </button>
          )}
          {mode === "open" && openSort !== "default" && (
            <span>{OPEN_GROUP_SORTS.find((option) => option.value === openSort)?.label}</span>
          )}

          {mode === "open" && onToggleGroupMode && (groupSelecting || safeClusters.length > 0) && (
            <button
              type="button"
              className="secondary-button cluster-group-select-mode"
              onClick={onToggleGroupMode}
              aria-pressed={groupSelecting}
            >
              {groupSelecting ? "Auswahl beenden" : "Gruppen auswählen"}
            </button>
          )}
          {mode === "people" && (
            <span>{countWithLabel(personEntries.length, "Person", "Personen")}</span>
          )}
        </div>
      )}
    </section>
  );
  if (!ready)
    return (
      <div className="cluster-nav-shell">
        {search}
        {isLoading && <ReviewPlaceholder>Gesichtsgruppen werden geladen …</ReviewPlaceholder>}
      </div>
    );

  return (
    <div className="cluster-nav-shell">
      {search}
      {archiveCategories}

      {mode === "people" && (
        <section className="cluster-nav-section cluster-nav-section--detail">
          <div className="cluster-nav-section__body cluster-nav-section__body--person-browser">
            {personEntries.length > 0 ? (
              <div className="cluster-person-tree">
                <div className="cluster-person-browser__summary">
                  <strong>Personen</strong>
                  {renderCountSummary(personSectionClusterCount, personSectionFaceCount)}
                </div>
                <div
                  className="cluster-person-tree__list"
                  role="group"
                  aria-label="Personen und Gesichtsgruppen"
                >
                  {personEntries
                    .slice(0, visiblePersonCount)
                    .map(({ personName, clusters, faceCount }) => {
                      const isExpanded = expandedPersonNames[personName] ?? false;
                      const isActivePerson =
                        selectedGroupName === personName && selectedReviewGroupKey === null;
                      const shortName = personInfo(personName).label ?? personName;
                      const abbreviated = shortName !== personName;
                      return (
                        <div key={personName} className="cluster-person-tree__item">
                          <button
                            type="button"
                            aria-expanded={isExpanded}
                            title={abbreviated ? personName : undefined}
                            aria-label={
                              abbreviated
                                ? `${personAccessibleName(shortName, personName)}, ${countWithLabel(clusters.length, "Gesichtsgruppe", "Gesichtsgruppen")} · ${countWithLabel(faceCount, "Gesicht", "Gesichter")}`
                                : undefined
                            }
                            className={`cluster-person-browser__person${isActivePerson ? " cluster-person-browser__person--active" : ""}`}
                            onClick={() => {
                              const shouldExpand = !isExpanded;
                              setExpandedPersonNames((current) => ({
                                ...current,
                                [personName]: shouldExpand,
                              }));
                            }}
                          >
                            <span className="cluster-person-tree__person-content">
                              <span
                                className={`cluster-person-tree__chevron${isExpanded ? " cluster-person-tree__chevron--expanded" : ""}`}
                                aria-hidden="true"
                              >
                                ›
                              </span>
                              <span>
                                <span className="cluster-person-browser__person-name">
                                  {shortName}
                                </span>
                                <span className="cluster-person-browser__person-meta">
                                  {countWithLabel(
                                    clusters.length,
                                    "Gesichtsgruppe",
                                    "Gesichtsgruppen",
                                  )}{" "}
                                  · {countWithLabel(faceCount, "Gesicht", "Gesichter")}
                                </span>
                              </span>
                            </span>
                          </button>
                          {isExpanded && (
                            <PersonClusterWindow
                              key={`${personName}\u0000${normalizedSearch}`}
                              clusters={clusters}
                              selected={selected}
                              renderCard={renderClusterCard}
                            />
                          )}
                        </div>
                      );
                    })}
                  {visiblePersonCount < personEntries.length && (
                    <button
                      className="cluster-nav-load-more"
                      onClick={() => setVisiblePersonCount((count) => count + LIST_BATCH_SIZE)}
                      type="button"
                    >
                      Weitere {Math.min(LIST_BATCH_SIZE, personEntries.length - visiblePersonCount)}{" "}
                      Personen
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div className="cluster-nav-empty-state">
                {normalizedSearch ? "Keine passenden Personen." : "Keine benannten Personen."}
              </div>
            )}
          </div>
        </section>
      )}

      {mode === "open" && selectionPanel}
      {selectGroups}

      {mode === "open" && (
        <section className="cluster-nav-section cluster-nav-section--detail">
          <div
            className="cluster-nav-section__body cluster-nav-section__body--scroll"
            ref={openQueue}
          >
            {openStart > 0 && (
              <button
                className="cluster-nav-load-more"
                onClick={() => {
                  openPageDirection.current = "earlier";
                  setOpenPage(openPageIndex - 1);
                }}
                type="button"
              >
                Frühere Gesichtsgruppen
              </button>
            )}
            {safeClusters.slice(openStart, openEnd).map(renderClusterCard)}
            {safeClusters.length === 0 && (
              <div className="cluster-nav-empty-state">
                {normalizedSearch
                  ? "Keine passenden Gesichtsgruppen."
                  : "Keine offenen Gesichtsgruppen."}
              </div>
            )}
            {openEnd < safeClusters.length && (
              <button
                className="cluster-nav-load-more"
                onClick={() => {
                  openPageDirection.current = "later";
                  setOpenPage(openPageIndex + 1);
                }}
                type="button"
              >
                Weitere {Math.min(LIST_BATCH_SIZE, safeClusters.length - openEnd)} Gesichtsgruppen
              </button>
            )}
          </div>
        </section>
      )}

      {allReviewEntries
        .filter((group) => mode === "archive" && openSectionKey === group.group_key)
        .map((group) => (
          <section
            key={group.group_key}
            className="cluster-nav-section cluster-nav-section--detail"
          >
            <div className="cluster-nav-section__body cluster-nav-section__body--scroll">
              {archiveError && onRetryArchive && (
                <div className="review-load-error" role="alert">
                  <p>{archiveError}</p>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={archiveLoading}
                    onClick={onRetryArchive}
                  >
                    Archivgesichter erneut laden
                  </button>
                </div>
              )}
              {matchingArchiveSections.length > 0
                ? matchingArchiveSections.map((section) => {
                    const isActiveSection = activeArchiveSectionKey === section.key;
                    return (
                      <button
                        key={section.key}
                        type="button"
                        className="cluster-archive-row"
                        aria-current={isActiveSection ? "true" : undefined}
                        onClick={() => onSelectArchiveSection?.(section.key)}
                      >
                        {section.representativeFaceId !== undefined && (
                          <img
                            className="cluster-list-row__portrait"
                            src={faceCropUrl(section.representativeFaceId)}
                            alt=""
                            decoding="async"
                            loading="lazy"
                            width={32}
                            height={32}
                          />
                        )}
                        <span>{section.label}</span>
                        <span
                          className="cluster-archive-row__count"
                          aria-label={countWithLabel(section.faceCount, "Gesicht", "Gesichter")}
                        >
                          {formatCount(section.faceCount)}
                        </span>
                      </button>
                    );
                  })
                : !archiveError && (
                    <div className="cluster-nav-empty-state">
                      {(isLoading || archiveLoading) && !archiveReady
                        ? "Gesichtsgruppen werden geladen …"
                        : normalizedSearch
                          ? "Keine passende Gesichtsgruppe gefunden."
                          : "Keine Gesichtsgruppen in diesem Bereich."}
                    </div>
                  )}
            </div>
          </section>
        ))}
    </div>
  );
};

export default ClusterList;
