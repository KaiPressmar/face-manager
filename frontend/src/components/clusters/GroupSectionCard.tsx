import React, { useCallback, useMemo } from "react";

import type { ClusterFace } from "../../utils/api";
import { countWithLabel, formatCount } from "../../utils/germanFormatting";
import ClusterFacesGrid from "./ClusterFacesGrid";
import { groupTitle } from "./openGroupFilters";

/** Callbacks of a card. They must keep their identity, or every card re-renders on each change. */
export interface GroupSectionActions {
  registerNode: (key: string, node: HTMLElement | null) => void;
  selectCluster: (clusterId: number) => void;
  markFaces: (faceIds: number[], selected: boolean) => void;
  reloadFaces: (clusterId: number) => void;
  toggleFace: (faceId: number) => void;
  openImage: (
    face: ClusterFace,
    groupFaces: ClusterFace[],
    groupLabel: string,
    opener: HTMLButtonElement,
  ) => void;
  getScrollContainer: () => HTMLElement | null;
}

export interface GroupSectionCardProps {
  sectionKey: string;
  clusterId: number | null;
  label: string;
  faceCount: number;
  faces: ClusterFace[];
  loaded: boolean;
  /** The group is still being placed by the background pass. */
  placementPending?: boolean;
  isActive: boolean;
  /** Faces of this group that are checked; the array only changes when this group's marks change. */
  checkedFaceIds: number[];
  selecting: boolean;
  /** Faces of an import that count as new; set only while one import is reviewed. */
  newFaceIds: ReadonlySet<number> | undefined;
  newCount: number;
  loadError: string | undefined;
  faceLoading: boolean;
  suppressRepeatedHeader: boolean;
  actions: GroupSectionActions;
}

function GroupSectionCardView({
  sectionKey,
  clusterId,
  label,
  faceCount,
  faces,
  loaded,
  placementPending,
  isActive,
  checkedFaceIds,
  selecting,
  newFaceIds,
  newCount,
  loadError,
  faceLoading,
  suppressRepeatedHeader,
  actions,
}: GroupSectionCardProps) {
  const sectionFaceIds = useMemo(
    () => faces.filter((face) => !newFaceIds || newFaceIds.has(face.id)).map((face) => face.id),
    [faces, newFaceIds],
  );
  const checked = useMemo(() => new Set(checkedFaceIds), [checkedFaceIds]);
  const allMarked =
    loaded && sectionFaceIds.length > 0 && sectionFaceIds.every((id) => checked.has(id));
  const ref = useCallback(
    (node: HTMLElement | null) => actions.registerNode(sectionKey, node),
    [actions, sectionKey],
  );
  const openImage = useCallback(
    (face: ClusterFace, groupFaces: ClusterFace[], opener: HTMLButtonElement) =>
      actions.openImage(face, groupFaces, label, opener),
    [actions, label],
  );
  const metadata = [
    label !== groupTitle({ face_count: faceCount }) &&
      countWithLabel(faceCount, "Gesicht", "Gesichter"),
    newCount > 0 && `${formatCount(newCount)} neu`,
    placementPending && "Wird einsortiert …",
  ]
    .filter(Boolean)
    .join(" · ");
  const sectionTitle = (
    <>
      <strong>{label}</strong>
      {metadata && <span>{metadata}</span>}
    </>
  );
  return (
    <section
      className={isActive ? "cluster-group-card cluster-group-card--active" : "cluster-group-card"}
      data-section-key={sectionKey}
      aria-label={label}
      tabIndex={-1}
      ref={ref}
    >
      {!suppressRepeatedHeader && (
        <header className="cluster-group-card__header">
          {clusterId === null ? (
            <div>{sectionTitle}</div>
          ) : (
            <button
              className="cluster-group-card__title"
              type="button"
              aria-current={isActive || undefined}
              tabIndex={isActive ? -1 : undefined}
              onClick={() => {
                if (!isActive) actions.selectCluster(clusterId);
              }}
            >
              {sectionTitle}
            </button>
          )}
          {selecting && (
            <button
              className="cluster-selection-status__link"
              type="button"
              disabled={!loaded || sectionFaceIds.length === 0}
              onClick={() => actions.markFaces(sectionFaceIds, !allMarked)}
            >
              {allMarked
                ? "Markierung entfernen"
                : newFaceIds
                  ? "Neue auswählen"
                  : "Alle auswählen"}
            </button>
          )}
        </header>
      )}
      {clusterId !== null && loadError && (
        <div className="review-load-error" role="alert">
          <p>
            {loadError}
            {loaded && " Die zuletzt geladenen Gesichter bleiben sichtbar."}
          </p>
          <button
            type="button"
            className="secondary-button"
            disabled={faceLoading}
            onClick={() => actions.reloadFaces(clusterId)}
          >
            Gesichter erneut laden
          </button>
        </div>
      )}
      {(!loadError || loaded) && (
        <ClusterFacesGrid
          active={isActive}
          faces={faces}
          newFaceIds={newFaceIds}
          getScrollContainer={actions.getScrollContainer}
          reservedCount={faceCount}
          loaded={loaded}
          selectedFaceIds={checkedFaceIds}
          selecting={selecting}
          onToggleFace={actions.toggleFace}
          onOpenImage={openImage}
        />
      )}
    </section>
  );
}

/** One stacked group. Re-renders only when its own data, marks or state change. */
const GroupSectionCard = React.memo(GroupSectionCardView);
export default GroupSectionCard;
