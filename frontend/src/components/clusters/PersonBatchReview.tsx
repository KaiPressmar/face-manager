import React, { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { useApiResource } from "../../hooks/useApiResource";
import { faceCropUrl, type PersonBatchGroup } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import { fetchPersonProfile } from "../../utils/personDirectoryApi";
import { usePersonLabeler } from "../../utils/personNames";
import {
  type BatchFocus,
  batchGroupKey,
  blockingConflictFaces,
  excludedBatchFaces,
  FACES_PER_GROUP,
  type FocusMove,
  isGroupExcluded,
  MAX_BATCH_ACCEPT_FACES,
  moveBatchFocus,
  selectedBatchFaces,
  selectedTotal,
} from "./personBatchSelection";
import { showActivity } from "../import/activityNavigation";
import {
  SUGGESTION_ACTIVITY_ID,
  suggestionBlockerActivityId,
  suggestionWorkLabel,
  useSuggestionActivity,
} from "./SuggestionActivity";
import LoadingStatus from "../shared/LoadingStatus";
import DialogFrame from "../shared/DialogFrame";
import ReviewActionPopover from "./ReviewActionPopover";
import type { BatchPerson, PersonBatchController } from "./usePersonBatchSuggestions";
import { useViewedFacePreviews } from "./useViewedFacePreviews";
import "./person-batch-review.css";

const EMPTY_SET: ReadonlySet<number> = new Set();
const EMPTY_KEYS: ReadonlySet<string> = new Set();
/** Groups this far (px) above and below the screen render their face previews; further ones only keep their tiles. */
const PREVIEW_MARGIN_PX = 700;
interface Props {
  batch: PersonBatchController;
  busy: boolean;
  personScoped: boolean;
  onOpenFace?: (faceId: number, token: string, opener: HTMLButtonElement) => void;
  onOpenUnnamed: () => void;
  wideEvidence: boolean;
  /**
   * Shown now. While hidden (another tab or the suggestion list) the review stays mounted, so viewed faces,
   * expanded faces and the keyboard position survive (#321), but it renders no face images and loads nothing.
   */
  shown?: boolean;
}

const facesLabel = (count: number) => countWithLabel(count, "Gesicht", "Gesichter");
const number = (value: number) => value.toLocaleString("de-DE");
const WIDE_GROUP_PREVIEW_FACES = 72;
const isInteractive = (el: HTMLElement) =>
  el.matches("button, a[href], input, select, textarea, [contenteditable]");

interface GroupProps {
  group: PersonBatchGroup;
  index: number;
  groupCount: number;
  /** Excluded faces of this group, as a stable string so unchanged groups skip rendering. */
  excludedKey: string;
  unavailableKey: string;
  conflictKey: string;
  focusedFace: number;
  previewCount: number;
  /** Close to the screen: only then are the face previews rendered. */
  near: boolean;
  viewedKey: string;
  disabled: boolean;
  onToggleFace: (faceId: number, previewLoaded: boolean) => void;
  onToggleGroup: (group: PersonBatchGroup) => void;
  onExpand: (key: string) => void;
  onFocusFace: (group: number, face: number) => void;
  onUnavailable: (faceId: number) => void;
  onOpenFace?: (faceId: number, opener: HTMLButtonElement) => void;
}

const BatchGroup = memo(function BatchGroup({
  group,
  index,
  groupCount,
  excludedKey,
  unavailableKey,
  conflictKey,
  focusedFace,
  previewCount,
  near,
  viewedKey,
  disabled,
  onToggleFace,
  onToggleGroup,
  onExpand,
  onFocusFace,
  onUnavailable,
  onOpenFace,
}: GroupProps) {
  const excluded = useMemo(
    () => new Set(excludedKey ? excludedKey.split(",").map(Number) : []),
    [excludedKey],
  );
  const unavailable = useMemo(
    () => new Set(unavailableKey ? unavailableKey.split(",").map(Number) : []),
    [unavailableKey],
  );
  const conflicting = useMemo(
    () => new Set(conflictKey ? conflictKey.split(",").map(Number) : []),
    [conflictKey],
  );
  const viewed = useMemo(
    () => new Set(viewedKey ? viewedKey.split(",").map(Number) : []),
    [viewedKey],
  );
  const key = batchGroupKey(group);
  const shown = group.face_ids.slice(0, previewCount);
  const hidden = group.face_ids.length - shown.length;
  const allExcluded = isGroupExcluded(excluded, group);
  const selectedCount = group.face_ids.filter(
    (id) => viewed.has(id) && !excluded.has(id) && !unavailable.has(id),
  ).length;
  const title = `Gruppe ${number(index + 1)} von ${number(groupCount)}`;
  return (
    <section
      className="person-batch-group"
      data-batch-group={index}
      data-batch-key={key}
      data-excluded={allExcluded || undefined}
      aria-label={`${title}: ${facesLabel(group.face_ids.length)}, ${selectedCount} ausgewählt`}
    >
      <header className="person-batch-group__header">
        <span>
          <strong>{group.cluster_id === null ? "Einzelne Gesichter" : title}</strong> ·{" "}
          <span className="person-batch-quantity">{facesLabel(group.face_ids.length)}</span>
        </span>
        <button
          type="button"
          className="person-batch-group__toggle"
          disabled={disabled}
          aria-keyshortcuts="X"
          onClick={() => onToggleGroup(group)}
        >
          {allExcluded ? "Gruppe wieder auswählen" : "Gruppe abwählen"}{" "}
          <kbd aria-hidden="true">X</kbd>
        </button>
      </header>
      <div className="person-batch-group__faces">
        {shown.map((faceId, faceIndex) => {
          const isUnavailable = unavailable.has(faceId);
          const selected = viewed.has(faceId) && !excluded.has(faceId) && !isUnavailable;
          return (
            <div
              key={faceId}
              className="person-batch-face"
              data-selected={selected || undefined}
              data-excluded={excluded.has(faceId) || undefined}
              data-unavailable={isUnavailable || undefined}
              data-review-conflict={conflicting.has(faceId) || undefined}
            >
              <button
                type="button"
                role="checkbox"
                className="person-batch-face__toggle"
                data-batch-face={faceId}
                data-seen={(viewed.has(faceId) && !isUnavailable) || undefined}
                data-group-index={index}
                data-face-index={faceIndex}
                aria-checked={selected}
                aria-disabled={isUnavailable || disabled || undefined}
                aria-label={`Gesicht ${faceIndex + 1} in ${title}`}
                tabIndex={focusedFace === faceIndex ? 0 : -1}
                onFocus={() => onFocusFace(index, faceIndex)}
                onClick={(event) => {
                  const preview = event.currentTarget.querySelector("img");
                  if (!isUnavailable && !disabled)
                    onToggleFace(faceId, !!preview?.complete && preview.naturalWidth > 0);
                }}
              >
                {isUnavailable ? (
                  <span className="person-batch-face__unavailable">Vorschau nicht verfügbar</span>
                ) : !near ? null : (
                  <img
                    src={faceCropUrl(faceId)}
                    alt=""
                    data-preview-face={faceId}
                    width={96}
                    height={96}
                    loading="lazy"
                    decoding="async"
                    onError={() => onUnavailable(faceId)}
                    onLoad={(event) => {
                      if (!event.currentTarget.naturalWidth) onUnavailable(faceId);
                    }}
                  />
                )}
              </button>
              {onOpenFace && !isUnavailable && (
                <button
                  type="button"
                  className="person-batch-face__open"
                  title="Originalfoto öffnen"
                  aria-label={`Originalfoto zu Gesicht ${faceIndex + 1} öffnen`}
                  onClick={(event) => onOpenFace(faceId, event.currentTarget)}
                >
                  ↗
                </button>
              )}
              {conflicting.has(faceId) && (
                <span className="person-batch-face__conflict">Widerspruch</span>
              )}
            </div>
          );
        })}
        {hidden > 0 && (
          <button type="button" className="person-batch-group__more" onClick={() => onExpand(key)}>
            +{hidden} weitere anzeigen
          </button>
        )}
      </div>
    </section>
  );
});

const PersonBatchCard: React.FC<{
  person: BatchPerson;
  batch: PersonBatchController;
  busy: boolean;
  shown: boolean;
  onOpenFace?: Props["onOpenFace"];
  wideEvidence: boolean;
}> = ({ person, batch, busy, shown, onOpenFace, wideEvidence }) => {
  const labelOf = usePersonLabeler();
  const name = labelOf(person.person_name);
  const { data: profile } = useApiResource(
    `person-batch-reference:${person.person_id}`,
    (signal) => fetchPersonProfile(person.person_id, signal),
    { active: shown },
  );
  const portrait = shown ? profile?.representative_face_id : null;
  const {
    state,
    toggleFace: toggleFaceOf,
    toggleGroup: toggleGroupOf,
    markUnavailable,
    loadMoreGroups,
  } = batch;
  const excluded = state.exclusions[person.person_id] ?? EMPTY_SET;
  const selected = useMemo(
    () => selectedBatchFaces(person.groups, excluded, state.unavailable),
    [excluded, person.groups, state.unavailable],
  );
  const selectedSet = useMemo(() => new Set(selected), [selected]);
  const excludedFaces = useMemo(
    () => excludedBatchFaces(person.groups, excluded),
    [excluded, person.groups],
  );
  const blocking = useMemo(
    () => blockingConflictFaces(person.conflict?.conflicts, selectedSet),
    [person.conflict, selectedSet],
  );
  const unavailableCount = person.groups.reduce(
    (sum, group) => sum + group.face_ids.filter((id) => state.unavailable.has(id)).length,
    0,
  );
  const moreGroups = person.nextGroupOffset < person.group_count;
  // „Accept all“ also covers the groups not loaded yet; exclusions only exist where the reviewer looked.
  const total = moreGroups
    ? selectedTotal(person.face_count, person.groups, excluded, state.unavailable)
    : selected.length;
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set<string>());
  const [near, setNear] = useState<ReadonlySet<string>>(EMPTY_KEYS);
  const [focus, setFocus] = useState<BatchFocus>({ group: 0, face: 0 });
  const [dismissing, setDismissing] = useState(false);
  const [confirmation, setConfirmation] = useState<{
    kind: "all" | "dismiss";
    token: string;
    count: number;
    unseen?: number;
    excluded?: ReadonlySet<number>;
  }>();
  const [explicitlyReviewed, setExplicitlyReviewed] = useState<ReadonlySet<number>>(EMPTY_SET);
  const acceptRef = useRef<HTMLButtonElement>(null);
  const confirmTextId = useId();
  const groupsRef = useRef<HTMLDivElement>(null);
  const visiblePreviews = useViewedFacePreviews(groupsRef, shown);
  const viewed = useMemo(
    () => new Set([...visiblePreviews, ...explicitlyReviewed]),
    [explicitlyReviewed, visiblePreviews],
  );
  const sentinelRef = useRef<HTMLDivElement>(null);
  const headingId = useId();
  const hintId = useId();
  const reasonId = useId();
  const conflictId = useId();
  // While a (partial) accept of this person is written, the card stays but cannot be changed.
  const saving = Boolean(state.progress[person.person_id]);
  const disabled = busy || dismissing || saving;
  const canAccept = !disabled && total > 0 && blocking.size === 0;

  // A group with a photo conflict shows all faces, so every conflicting face can be reached.
  const conflictFaces = useMemo(
    () => new Set(person.conflict?.conflicts.flat() ?? []),
    [person.conflict],
  );
  const isExpanded = (group: PersonBatchGroup) =>
    expanded.has(batchGroupKey(group)) ||
    (conflictFaces.size > 0 && group.face_ids.some((id) => conflictFaces.has(id)));
  const previewLimit = wideEvidence ? WIDE_GROUP_PREVIEW_FACES : FACES_PER_GROUP;
  const visibleCounts = useMemo(
    () =>
      person.groups.map((group) =>
        isExpanded(group) ? group.face_ids.length : Math.min(previewLimit, group.face_ids.length),
      ),
    [conflictFaces, expanded, person.groups, previewLimit],
  );
  const viewedFaces = useMemo(
    () => new Set(selected.filter((id) => viewed.has(id))),
    [selected, viewed],
  );
  const viewedSelected = viewedFaces.size;
  const viewedBlocking = blockingConflictFaces(person.conflict?.conflicts, viewedFaces);
  const canAcceptViewed = !disabled && viewedSelected > 0 && viewedBlocking.size === 0;

  // Prefetch nearby groups independently of whether a loaded preview was viewed.
  useEffect(() => {
    const root = groupsRef.current;
    if (!shown || !root || typeof IntersectionObserver === "undefined") return;
    const elements = [...root.querySelectorAll<HTMLElement>("[data-batch-key]")];
    const keyOf = (element: Element) => (element as HTMLElement).dataset.batchKey ?? "";
    const previews = new IntersectionObserver(
      (entries) =>
        setNear((current) => {
          let next: Set<string> | undefined;
          for (const entry of entries) {
            const key = keyOf(entry.target);
            if (entry.isIntersecting === current.has(key)) continue;
            next ??= new Set(current);
            if (entry.isIntersecting) next.add(key);
            else next.delete(key);
          }
          return next ?? current;
        }),
      { rootMargin: `${PREVIEW_MARGIN_PX}px 0px` },
    );
    elements.forEach((element) => previews.observe(element));
    return () => previews.disconnect();
  }, [person.groups, shown]);

  // Load the next page of groups before the reviewer reaches the end.
  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!shown || !sentinel || !moreGroups || person.loadingGroups || person.groupError) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) void loadMoreGroups(person.person_id);
      },
      { rootMargin: "900px 0px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [
    loadMoreGroups,
    moreGroups,
    person.groupError,
    person.loadingGroups,
    person.person_id,
    shown,
  ]);

  // Groups can shrink after a reload; keep one face reachable with Tab.
  const focusGroup = Math.max(0, Math.min(focus.group, person.groups.length - 1));
  const focusFaceIndex = Math.max(0, Math.min(focus.face, (visibleCounts[focusGroup] ?? 1) - 1));

  const focusTile = (next: BatchFocus) => {
    setFocus(next);
    const tile = groupsRef.current?.querySelector<HTMLElement>(
      `[data-group-index="${next.group}"][data-face-index="${next.face}"]`,
    );
    tile?.focus({ preventScroll: true });
    tile?.scrollIntoView({ block: "nearest" });
  };

  const unseenSelected = total - viewedSelected;
  const confirmationCurrent =
    !!confirmation &&
    confirmation.token === person.token &&
    (confirmation.kind === "all"
      ? canAccept && confirmation.count === total
      : !disabled &&
        confirmation.count === excludedFaces.length &&
        excludedFaces.every((id) => confirmation.excluded?.has(id)));
  const cancelConfirm = () => setConfirmation(undefined);
  const acceptViewed = () => {
    if (canAcceptViewed) batch.accept(person.person_id, "viewed", viewedFaces);
  };
  const confirm = async () => {
    if (!confirmationCurrent || !confirmation) return;
    cancelConfirm();
    if (confirmation.kind === "all") {
      batch.accept(person.person_id, "all", undefined, confirmation.count);
      return;
    }
    setDismissing(true);
    try {
      await batch.dismissExcluded(person.person_id);
    } finally {
      setDismissing(false);
    }
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return;
    const target = event.target as HTMLElement;
    if (target.matches("input, select, textarea, [contenteditable]")) return;
    // A held Enter must never repeat an action, not even the native click of a focused button.
    if (event.key === "Enter" && event.repeat) {
      event.preventDefault();
      return;
    }
    if (confirmation) return;
    const onTile = target.matches("[data-batch-face]");
    // The focused tile is the truth; state may lag behind fast key repeats. Elsewhere in the card the last tile counts.
    const current = onTile
      ? { group: Number(target.dataset.groupIndex), face: Number(target.dataset.faceIndex) }
      : { group: focusGroup, face: focusFaceIndex };
    const moves: Record<string, FocusMove> = {
      ArrowRight: "next-face",
      ArrowLeft: "previous-face",
      j: "next-group",
      J: "next-group",
      k: "previous-group",
      K: "previous-group",
      Home: "first",
      End: "last",
    };
    const move = moves[event.key];
    const grouped = event.key.length === 1 && "jJkK".includes(event.key);
    if (move && (onTile || grouped)) {
      event.preventDefault();
      focusTile(moveBatchFocus(visibleCounts, current, move));
      if (move === "next-group" && current.group >= person.groups.length - 2 && moreGroups)
        void loadMoreGroups(person.person_id);
      return;
    }
    // X toggles only the group of the focused tile, so a group out of view is never re-selected by accident.
    if ((event.key === "x" || event.key === "X") && onTile) {
      event.preventDefault();
      const group = person.groups[current.group];
      if (group && !disabled) toggleGroupOf(person.person_id, group);
      return;
    }
    // Enter accepts from a face tile (a single face is toggled with Space or a click); never from other controls.
    if (event.key === "Enter" && (onTile || !isInteractive(target))) {
      event.preventDefault();
      acceptViewed();
    }
  };

  const toggleFace = React.useCallback(
    (faceId: number, previewLoaded: boolean) => {
      if (viewed.has(faceId) || excluded.has(faceId)) toggleFaceOf(person.person_id, faceId);
      else if (previewLoaded) setExplicitlyReviewed((current) => new Set([...current, faceId]));
    },
    [excluded, person.person_id, toggleFaceOf, viewed],
  );
  const toggleGroup = React.useCallback(
    (group: PersonBatchGroup) => toggleGroupOf(person.person_id, group),
    [person.person_id, toggleGroupOf],
  );
  const expand = React.useCallback(
    (key: string) => setExpanded((current) => new Set([...current, key])),
    [],
  );
  const focusFace = React.useCallback(
    (group: number, face: number) =>
      setFocus((current) =>
        current.group === group && current.face === face ? current : { group, face },
      ),
    [],
  );
  const openFace = React.useMemo(
    () =>
      onOpenFace
        ? (faceId: number, opener: HTMLButtonElement) => onOpenFace(faceId, person.token, opener)
        : undefined,
    [onOpenFace, person.token],
  );

  return (
    <section
      className="person-batch-card"
      aria-labelledby={headingId}
      data-person-batch={person.person_id}
      onKeyDown={onKeyDown}
    >
      <header className="person-batch-card__header">
        {portrait && (
          <img
            src={faceCropUrl(portrait)}
            width={56}
            height={56}
            alt={`Vergleichsfoto von „${name}“`}
            onError={(event) => {
              event.currentTarget.hidden = true;
            }}
          />
        )}
        <div>
          <h2 id={headingId} tabIndex={-1} data-batch-heading>
            Gehören diese Gesichter zu „{name}“?
          </h2>
          <p id={hintId} className="person-batch-card__hint">
            <span className="person-batch-quantity">{facesLabel(person.face_count)}</span>
            {" · Gesehene Gesichter sind markiert."}
          </p>
        </div>
      </header>
      {person.notice && (
        <p className="review-workflow-feedback" role="status">
          {person.notice}
        </p>
      )}
      {blocking.size > 0 && (
        <div className="review-workflow-feedback">
          <span id={conflictId} role="alert">
            {person.conflict?.message}
          </span>
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              const tile = groupsRef.current?.querySelector<HTMLElement>(
                "[data-review-conflict] [data-batch-face]",
              );
              tile?.focus();
              tile?.scrollIntoView({ block: "center" });
            }}
          >
            Ersten Widerspruch anzeigen
          </button>
        </div>
      )}
      <div ref={groupsRef} className="person-batch-card__groups" aria-describedby={hintId}>
        {person.groups.map((group, index) => {
          const ids = group.face_ids;
          return (
            <BatchGroup
              key={batchGroupKey(group)}
              group={group}
              index={index}
              groupCount={person.group_count}
              excludedKey={ids.filter((id) => excluded.has(id)).join(",")}
              unavailableKey={ids.filter((id) => state.unavailable.has(id)).join(",")}
              conflictKey={blocking.size ? ids.filter((id) => blocking.has(id)).join(",") : ""}
              focusedFace={focusGroup === index ? focusFaceIndex : -1}
              previewCount={visibleCounts[index]}
              near={shown && (near.has(batchGroupKey(group)) || index < 2)}
              viewedKey={ids.filter((id) => viewed.has(id)).join(",")}
              disabled={disabled}
              onToggleFace={toggleFace}
              onToggleGroup={toggleGroup}
              onExpand={expand}
              onFocusFace={focusFace}
              onUnavailable={markUnavailable}
              onOpenFace={openFace}
            />
          );
        })}
        <div ref={sentinelRef} className="person-batch-card__more">
          {person.loadingGroups && <p role="status">Weitere Gruppen werden geladen …</p>}
          {person.groupError && (
            <div className="review-workflow-feedback">
              <span role="alert">{person.groupError}</span>
              <button
                type="button"
                className="secondary-button"
                onClick={() => void loadMoreGroups(person.person_id)}
              >
                Erneut laden
              </button>
            </div>
          )}
          {moreGroups && !person.loadingGroups && !person.groupError && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => void loadMoreGroups(person.person_id)}
            >
              Weitere Gruppen laden
            </button>
          )}
        </div>
      </div>
      <footer className="person-batch-card__actions">
        <button
          ref={acceptRef}
          type="button"
          className="primary-button"
          disabled={!canAcceptViewed}
          aria-keyshortcuts="Enter"
          aria-describedby={viewedBlocking.size ? conflictId : reasonId}
          onClick={acceptViewed}
        >
          {viewedSelected > 0
            ? facesLabel(viewedSelected) + " zuordnen"
            : "Geprüfte Gesichter zuordnen"}
        </button>
        <button
          type="button"
          className="person-batch-card__skip"
          disabled={dismissing}
          onClick={() => batch.skip(person.person_id)}
        >
          Überspringen
        </button>
        {(unseenSelected > 0 || excludedFaces.length > 0 || unavailableCount > 0) && (
          <ReviewActionPopover label="Weitere Vorschlagsaktionen" triggerText="…">
            {unseenSelected > 0 && (
              <button
                type="button"
                className="secondary-button"
                disabled={!canAccept}
                onClick={() =>
                  setConfirmation({
                    kind: "all",
                    token: person.token,
                    count: total,
                    unseen: unseenSelected,
                  })
                }
              >
                Alle {facesLabel(total)} der Auswahl zuordnen …
              </button>
            )}
            {excludedFaces.length > 0 && (
              <button
                type="button"
                className="secondary-button"
                disabled={disabled}
                onClick={() =>
                  setConfirmation({
                    kind: "dismiss",
                    token: person.token,
                    count: excludedFaces.length,
                    excluded: new Set(excludedFaces),
                  })
                }
              >
                {facesLabel(excludedFaces.length)} nicht mehr vorschlagen …
              </button>
            )}
            {unavailableCount > 0 && (
              <button
                type="button"
                className="secondary-button"
                onClick={() =>
                  batch.retryUnavailable(
                    person.groups.flatMap((group) =>
                      group.face_ids.filter((id) => state.unavailable.has(id)),
                    ),
                  )
                }
              >
                Fehlende Vorschauen erneut laden
              </button>
            )}
          </ReviewActionPopover>
        )}
        <p role="status" id={reasonId}>
          {saving ? (
            "Zuordnung wird gespeichert …"
          ) : (
            <span>
              {name}
              {unseenSelected > 0 && (
                <>
                  {" · "}
                  <span className="person-batch-quantity">{facesLabel(unseenSelected)}</span>
                  {" noch nicht gesehen"}
                </>
              )}
            </span>
          )}
        </p>
      </footer>
      {confirmation &&
        createPortal(
          <div
            className="modal-backdrop"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) cancelConfirm();
            }}
          >
            <DialogFrame
              title={
                confirmation.kind === "all" ? "Ganze Auswahl zuordnen?" : "Vorschläge ablehnen?"
              }
              className="person-batch-card__confirm"
              onClose={cancelConfirm}
              describedBy={confirmTextId}
              returnFocusRef={acceptRef}
            >
              <p id={confirmTextId}>
                {!confirmationCurrent ? (
                  "Die Vorschläge haben sich geändert. Prüfe die Auswahl erneut."
                ) : confirmation.kind === "all" ? (
                  <>
                    {facesLabel(confirmation.count)} werden „{name}“ zugeordnet. Davon hast du{" "}
                    {facesLabel(confirmation.unseen ?? 0)} noch nicht gesehen.
                  </>
                ) : (
                  <>
                    {facesLabel(confirmation.count)} werden „{name}“ nicht mehr vorgeschlagen.
                    Anders als beim Überspringen bleibt diese Entscheidung gespeichert. Du kannst
                    sie im Personenprofil aufheben.
                  </>
                )}
              </p>
              <div>
                <button
                  type="button"
                  className="secondary-button"
                  data-initial-focus
                  onClick={cancelConfirm}
                >
                  Abbrechen
                </button>
                <button
                  type="button"
                  className="primary-button"
                  disabled={!confirmationCurrent}
                  onClick={() => void confirm()}
                >
                  {confirmation.kind === "all"
                    ? "Alle " + facesLabel(confirmation.count) + " zuordnen"
                    : facesLabel(confirmation.count) + " ablehnen"}
                </button>
              </div>
            </DialogFrame>
          </div>,
          document.body,
        )}
    </section>
  );
};

const PersonBatchReview: React.FC<Props> = ({
  batch,
  busy,
  personScoped,
  onOpenFace,
  onOpenUnnamed,
  shown = true,
  wideEvidence,
}) => {
  const labelOf = usePersonLabeler();
  const { state, active } = batch;
  const suggestionActivity = useSuggestionActivity();
  const batchPhase = suggestionActivity && suggestionWorkLabel(suggestionActivity, "batch");
  const blockingImport = suggestionBlockerActivityId(suggestionActivity, "batch");
  const rootRef = useRef<HTMLDivElement>(null);
  const previousActive = useRef<number | null>(null);

  // After the queue moves on, keep the keyboard on the next person's faces.
  useLayoutEffect(() => {
    const id = active?.person_id ?? null;
    const before = previousActive.current;
    previousActive.current = id;
    if (!shown || before === null || before === id) return;
    const root = rootRef.current;
    if (
      !root ||
      (!root.contains(document.activeElement) && document.activeElement !== document.body)
    )
      return;
    const target =
      root.querySelector<HTMLElement>("[data-batch-face][tabindex='0']") ??
      root.querySelector<HTMLElement>("[data-batch-heading]");
    target?.focus({ preventScroll: true });
    root.closest<HTMLElement>(".page-content")?.scrollTo({ top: 0 });
  }, [active?.person_id]);

  if (!state.loaded && (state.loading || !state.error)) {
    return shown ? (
      <div className="review-workflow-feedback">
        <LoadingStatus>Der Stand der Sammelvorschläge wird geladen …</LoadingStatus>
      </div>
    ) : null;
  }
  return (
    <div
      ref={rootRef}
      className="person-batch-review"
      aria-busy={state.loading || undefined}
      hidden={!shown}
    >
      {state.error && (
        <div className="review-workflow-feedback">
          <span role="alert">{state.error}</span>
          <button type="button" className="secondary-button" onClick={() => void batch.reload()}>
            Erneut laden
          </button>
        </div>
      )}
      {!state.reviewable && !state.error && (
        <section className="review-inbox-empty person-batch-review__pending">
          <h2 tabIndex={-1}>
            {state.pending
              ? "Vorschläge sind noch nicht bereit"
              : "Derzeit keine prüfbaren Sammelvorschläge"}
          </h2>
          {state.pending && (
            <p role="status">
              {batchPhase ?? "Die Vorschläge stehen zur Aktualisierung an."} Du kannst inzwischen
              einzelne Gruppen prüfen.
            </p>
          )}
          <div className="person-batch-review__empty-actions">
            {state.pending && (
              <button
                type="button"
                className="secondary-button"
                disabled={state.loading}
                onClick={() => void batch.reload()}
              >
                Status erneut prüfen
              </button>
            )}
            {state.pending && suggestionActivity && (
              <button
                type="button"
                className="secondary-button"
                onClick={() => showActivity(blockingImport ?? SUGGESTION_ACTIVITY_ID)}
              >
                {blockingImport ? "Import in Aktivitäten ansehen" : "In Aktivitäten ansehen"}
              </button>
            )}
          </div>
        </section>
      )}
      {state.reviewable && state.pending && state.persons.length > 0 && (
        <div className="review-workflow-feedback">
          <span role="status">
            {batchPhase ?? "Die Vorschläge stehen zur Aktualisierung an."} Du kannst die angezeigten
            weiter prüfen.
          </span>
          {blockingImport && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => showActivity(blockingImport)}
            >
              Import in Aktivitäten ansehen
            </button>
          )}
        </div>
      )}
      {state.reviewable && state.persons.length === 0 && !state.error && (
        <section className="review-inbox-empty">
          <h2 tabIndex={-1} data-batch-heading>
            {personScoped
              ? "Keine Sammelvorschläge für diese Person"
              : "Keine Sammelvorschläge offen"}
          </h2>
          <div className="person-batch-review__empty-actions">
            {!personScoped && (
              <button type="button" className="primary-button" onClick={onOpenUnnamed}>
                Ohne Namen öffnen
              </button>
            )}
          </div>
        </section>
      )}
      {Object.entries(state.progress).map(([id, progress]) => (
        <p key={id} className="review-workflow-feedback person-batch-progress" role="status">
          <span>
            {progress.phase === "waiting"
              ? `„${labelOf(progress.personName)}“ wartet auf das Speichern …`
              : progress.phase === "loading"
                ? `Alle Vorschläge für „${labelOf(progress.personName)}“ werden geladen …`
                : progress.total <= MAX_BATCH_ACCEPT_FACES
                  ? `${facesLabel(progress.total)} ${progress.total === 1 ? "wird" : "werden"} „${labelOf(progress.personName)}“ zugeordnet …`
                  : `${number(progress.done)} von ${number(progress.total)} Gesichtern „${labelOf(progress.personName)}“ zugeordnet …`}
          </span>
          {progress.phase === "saving" && progress.total > MAX_BATCH_ACCEPT_FACES && (
            <progress
              max={progress.total}
              value={progress.done}
              aria-label={`Fortschritt für „${labelOf(progress.personName)}“`}
            />
          )}
        </p>
      ))}
      {state.persons.length > 1 && !personScoped && (
        <nav className="person-batch-queue" aria-label="Personen mit Sammelvorschlägen">
          {state.persons.map((person) => (
            <button
              type="button"
              key={person.person_id}
              aria-current={person.person_id === active?.person_id ? "true" : undefined}
              onClick={() => batch.setActive(person.person_id)}
            >
              {labelOf(person.person_name)} <b>{number(person.face_count)}</b>
            </button>
          ))}
          {state.total > state.persons.length && (
            <button
              type="button"
              className="person-batch-queue__more"
              onClick={() => void batch.loadMorePersons()}
            >
              Weitere Personen
            </button>
          )}
        </nav>
      )}
      {active && (
        <PersonBatchCard
          key={active.person_id}
          person={active}
          batch={batch}
          busy={busy}
          shown={shown}
          wideEvidence={wideEvidence}
          onOpenFace={onOpenFace}
        />
      )}
    </div>
  );
};

export default PersonBatchReview;
