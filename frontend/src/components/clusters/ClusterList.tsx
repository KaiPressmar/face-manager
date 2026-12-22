import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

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
import ReviewActionPopover from "./ReviewActionPopover";
import "./cluster-list.css";

const UNKNOWN_PERSON_LABEL = "Noch zu prüfen";
const REVIEW_GROUP_LABELS: Record<string, string> = {
  unknown_person: "Unbekannte Personen",
  not_face: "Keine Gesichter",
};
const LIST_BATCH_SIZE = 100;
export { MAX_GROUP_SELECTION } from "./groupSelectionLimits";

export interface ArchiveSectionSummary {
  key: string;
  label: string;
  faceCount: number;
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
  /** „Ohne Namen“: size order and filter, applied by the page to `clusters`. */
  openSort?: OpenGroupSort;
  onOpenSort?: (sort: OpenGroupSort) => void;
  openSize?: OpenGroupSize;
  onOpenSize?: (size: OpenGroupSize) => void;
  /** Open groups before the size filter, to show how many are hidden. */
  openTotal?: number;
  /** Person proposed for an open group; makes the list searchable by person name. */
  suggestedNames?: ReadonlyMap<number, string>;
  /** Groups chosen for one shared action, and their faces. */
  groupSelection?: ReadonlySet<number>;
  groupSelectionFaces?: number;
  onToggleGroup?: (clusterId: number) => void;
  onSelectGroups?: (clusterIds: number[], selected: boolean) => void;
  selectionPanel?: React.ReactNode;
  /** Reports whether a search in "Ohne Namen" matches no group at all. */
  onOpenSearchEmpty?: (empty: boolean) => void;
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
  onSelectGroups,
  selectionPanel,
  onOpenSearchEmpty,
}) => {
  const safeClusters = Array.isArray(clusters) ? clusters : [];
  const clusterRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const [openSectionKey, setOpenSectionKey] = useState<string | null>(null);
  const [expandedPersonNames, setExpandedPersonNames] = useState<Record<string, boolean>>({});
  const [visibleOpenCount, setVisibleOpenCount] = useState(LIST_BATCH_SIZE);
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

  const matchesUnknown = (cluster: ClusterSummary) => {
    if ((cluster.person_name || "").trim()) {
      return false;
    }
    const clusterLabel = `Gruppe ${cluster.cluster_id}`;
    const customClusterLabel = cluster.cluster_label?.trim() || "";
    const suggested = suggestedNames?.get(cluster.cluster_id);
    return (
      (suggested ? matchesPersonSearch(suggested) : false) ||
      matchesSearch(groupTitle(cluster)) ||
      matchesSearch(UNKNOWN_PERSON_LABEL) ||
      matchesSearch(clusterLabel) ||
      matchesSearch(String(cluster.cluster_id)) ||
      (customClusterLabel ? matchesSearch(customClusterLabel) : false)
    );
  };
  // A search without any hit shows the empty state, not the group that happens to be open.
  const unknownHits = safeClusters.filter(matchesUnknown);
  const openSearchEmpty = mode === "open" && normalizedSearch !== "" && unknownHits.length === 0;
  const unknownClusters = openSearchEmpty
    ? []
    : safeClusters.filter(
        (cluster) =>
          !(cluster.person_name || "").trim() &&
          (cluster.cluster_id === selected || matchesUnknown(cluster)),
      );
  useEffect(() => {
    onOpenSearchEmpty?.(openSearchEmpty);
  }, [onOpenSearchEmpty, openSearchEmpty]);

  const allReviewEntries = reviewGroups
    .filter((group) => group.group_key !== "unassigned")
    .map((group) => ({
      ...group,
      sectionLabel: REVIEW_GROUP_LABELS[group.group_key] || group.label,
    }));
  // The overview buttons filter on the group label; the detail list below stays
  // reachable even when only a sub-group matches the search.
  const groupedReviewEntries = allReviewEntries.filter((group) =>
    matchesSearch(group.sectionLabel),
  );
  const matchingArchiveSections = archiveSections.filter((section) => matchesSearch(section.label));

  useEffect(() => {
    setVisibleOpenCount(LIST_BATCH_SIZE);
    setVisiblePersonCount(LIST_BATCH_SIZE);
  }, [mode, normalizedSearch]);

  const visibleReviewGroupCount = groupedReviewEntries.length;
  const visibleModeItemCount =
    mode === "open"
      ? unknownClusters.length
      : mode === "people"
        ? personEntries.length
        : groupedReviewEntries.length + matchingArchiveSections.length;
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

  if (isLoading) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {Array.from({ length: 6 }).map((_, idx) => (
          <div
            key={idx}
            className="skeleton-card"
            style={{
              height: "64px",
              width: "100%",
            }}
          />
        ))}
      </div>
    );
  }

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
    const card = (
      <button
        key={cluster.cluster_id}
        type="button"
        data-cluster-id={cluster.cluster_id}
        className={`cluster-person-browser__cluster-card${mode === "open" ? " cluster-list-row--open" : ""}${portrait ? " cluster-list-row--with-portrait" : ""}`}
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
          {details && <small>{details}</small>}
        </span>
      </button>
    );
    if (mode !== "open" || !onToggleGroup) return card;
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
            onChange={() => onToggleGroup(cluster.cluster_id)}
          />
        </label>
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

  if (!ready)
    return isLoading ? (
      <p className="review-load-status" role="status">
        Gesichtsgruppen werden geladen …
      </p>
    ) : null;

  const openFilters = (onOpenSort || onOpenSize) && (
    <div className="cluster-open-filters">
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
    </div>
  );
  const selectGroups =
    mode === "open" &&
    onSelectGroups &&
    unknownClusters.length > 0 &&
    (() => {
      const visibleIds = unknownClusters.map((cluster) => cluster.cluster_id);
      const chosen = groupSelection ?? new Set<number>();
      const allChosen = visibleIds.every((id) => chosen.has(id));
      // Both limits of one action apply while choosing; the label says how many groups it takes.
      const plan = planGroupSelection(unknownClusters, chosen, groupSelectionFaces);
      return (
        <button
          type="button"
          className="cluster-selection-status__link"
          disabled={!allChosen && plan.add.length === 0}
          title={!allChosen && plan.limitedBy ? groupLimitText(plan.limitedBy) : undefined}
          // The page applies the same plan to all visible groups, so it can name the limit that stopped it.
          onClick={() => onSelectGroups(visibleIds, !allChosen)}
        >
          {allChosen
            ? "Sichtbare abwählen"
            : selectGroupsLabel(visibleIds.length, plan, chosen.size)}
        </button>
      );
    })();

  const openFilterAction = mode === "open" && (openFilters || importFilter || searchAction);
  const filterCount = Number(openSize !== "all") + Number(Boolean(importFiltered));
  const hasFilterAction = openFilterAction || searchAction;
  return (
    <div className="cluster-nav-shell">
      <section className="cluster-nav-search">
        <div
          className={`cluster-nav-search__row${hasFilterAction ? " cluster-nav-search__row--with-action" : ""}`}
        >
          <label className="cluster-nav-search__field">
            <input
              aria-label={mode === "people" ? "Person suchen" : "Gesichtsgruppe suchen"}
              value={searchTerm}
              onChange={(event) => onSearch(event.target.value)}
              placeholder={mode === "people" ? "Person suchen" : "Gruppe suchen"}
              className="cluster-nav-search__input"
              type="search"
            />
          </label>
          {openFilterAction ? (
            <ReviewActionPopover
              label={filterCount ? `Filter (${filterCount})` : "Filter"}
              keepMounted
            >
              <div className="cluster-queue-filters">
                {importFilter}
                {openFilters}
                {searchAction}
              </div>
            </ReviewActionPopover>
          ) : (
            searchAction
          )}
        </div>

        <div className="cluster-nav-search__meta">
          {mode === "open" && (
            <span>
              {countWithLabel(unknownClusters.length, "Gruppe", "Gruppen")}
              {openTotal !== undefined &&
                openTotal > safeClusters.length &&
                ` von ${formatCount(openTotal)}`}{" "}
            </span>
          )}

          {selectGroups && (
            <ReviewActionPopover label="Auswahl">{selectGroups}</ReviewActionPopover>
          )}
          {mode === "people" && (
            <span>{countWithLabel(personEntries.length, "Person", "Personen")}</span>
          )}
          {mode === "archive" && (
            <span>{countWithLabel(visibleReviewGroupCount, "Kategorie", "Kategorien")}</span>
          )}
        </div>
      </section>

      {mode === "archive" && (
        <>
          <p className="cluster-archive-explanation">
            „Unbekannte Personen“ enthält bewusst aussortierte Gesichter. „Keine Gesichter“ enthält
            Fehlerkennungen.
          </p>
          <section className="cluster-nav-overview cluster-nav-overview--archive">
            {groupedReviewEntries.map((group) => (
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
                <strong>{countWithLabel(group.face_count, "Gesicht", "Gesichter")}</strong>
              </button>
            ))}
          </section>
        </>
      )}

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

      {mode === "open" && (
        <section className="cluster-nav-section cluster-nav-section--detail">
          <div className="cluster-nav-section__body cluster-nav-section__body--scroll">
            {unknownClusters
              .slice(0, visibleOpenCount)
              .map((cluster) => renderClusterCard(cluster))}
            {unknownClusters.length === 0 && (
              <div className="cluster-nav-empty-state">
                {normalizedSearch
                  ? "Keine passenden Gesichtsgruppen."
                  : "Keine offenen Gesichtsgruppen."}
              </div>
            )}
            {visibleOpenCount < unknownClusters.length && (
              <button
                className="cluster-nav-load-more"
                onClick={() => setVisibleOpenCount((count) => count + LIST_BATCH_SIZE)}
                type="button"
              >
                Weitere {Math.min(LIST_BATCH_SIZE, unknownClusters.length - visibleOpenCount)}{" "}
                Gesichtsgruppen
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
              <div className="cluster-nav-detail-title">
                <strong>{group.sectionLabel}</strong>
                {renderCountSummary(group.cluster_count, group.face_count)}
              </div>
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
                        className={`neon-card${isActiveSection ? " neon-card--active" : ""}`}
                        aria-current={isActiveSection ? "true" : undefined}
                        onClick={() => onSelectArchiveSection?.(section.key)}
                        style={{
                          width: "100%",
                          cursor: "pointer",
                          padding: "10px",
                          minHeight: "52px",
                          textAlign: "left",
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 8,
                        }}
                      >
                        <span style={{ fontSize: 13, fontWeight: 700, minWidth: 0 }}>
                          {section.label}
                        </span>
                        <span
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            color: "var(--on-accent)",
                            background: "var(--neon-cyan)",
                            borderRadius: 999,
                            padding: "2px 8px",
                            flexShrink: 0,
                          }}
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

      {normalizedSearch && visibleModeItemCount === 0 && !archiveError && !archiveLoading && (
        <div className="cluster-nav-empty-state">
          Keine Treffer für <strong>{searchTerm}</strong>.
        </div>
      )}
    </div>
  );
};

export default ClusterList;
