import React, { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";

import { faceCropUrl, type PersonBatchGroup } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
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
  onShowGroups: () => void;
  onOpenUnnamed: () => void;
  wideEvidence: boolean;
  /**
   * Shown now. While hidden (another tab or „Einzelne Gruppen“) the review stays mounted, so viewed faces,
   * expanded faces and the keyboard position survive (#321), but it renders no face images and loads nothing.
   */
  shown?: boolean;
}

const facesLabel = (count: number) => countWithLabel(count, "Gesicht", "Gesichter");
const number = (value: number) => value.toLocaleString("de-DE");
/** Faces the reviewer has not seen need a confirmation from this many (or 10 %, at least `FLOOR`) on. */
const UNSEEN_CONFIRM_MIN = 50;
const UNSEEN_CONFIRM_SHARE = 0.1;
const UNSEEN_CONFIRM_FLOOR = 5;
const WIDE_GROUP_PREVIEW_FACES = 72;
const isInteractive = (el: HTMLElement) =>
  el.matches("button, a[href], input, select, textarea, [contenteditable]");
/** „von 1 geladenen Gesicht“ / „von 12 geladenen Gesichtern“ */
const ofLoadedFaces = (count: number) =>
  `von ${number(count)} geladenen ${count === 1 ? "Gesicht" : "Gesichtern"}`;

function headline(faceCount: number, groupCount: number, name: string) {
  const verb = faceCount === 1 ? "sieht" : "sehen";
  return `${facesLabel(faceCount)} in ${countWithLabel(groupCount, "Gruppe", "Gruppen")} ${verb} aus wie ${name}`;
}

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
  onToggleFace: (faceId: number) => void;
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
    (id) => !excluded.has(id) && !unavailable.has(id),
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
          {facesLabel(group.face_ids.length)}
          {selectedCount < group.face_ids.length && ` · ${number(selectedCount)} ausgewählt`}
        </span>
        <button
          type="button"
          className="person-batch-group__toggle"
          tabIndex={-1}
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
          const selected = !excluded.has(faceId) && !isUnavailable;
          return (
            <div
              key={faceId}
              className="person-batch-face"
              data-selected={selected || undefined}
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
                onClick={() => {
                  if (!isUnavailable && !disabled) onToggleFace(faceId);
                }}
              >
                {isUnavailable ? (
                  <span className="person-batch-face__unavailable">Vorschau nicht verfügbar</span>
                ) : !near ? null : (
                  <img
                    src={faceCropUrl(faceId)}
                    alt=""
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
                  tabIndex={-1}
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
  const loadedFaces = batch.loadedFaceCount(person.groups);
  const unavailableCount = person.groups.reduce(
    (sum, group) => sum + group.face_ids.filter((id) => state.unavailable.has(id)).length,
    0,
  );
  const moreGroups = person.nextGroupOffset < person.group_count;
  // „Accept all“ also covers the groups not loaded yet; exclusions only exist where the reviewer looked.
  const total = moreGroups
    ? selectedTotal(person.face_count, person.groups, excluded, state.unavailable)
    : selected.length;
  const unloadedFaces = Math.max(0, person.face_count - loadedFaces);
  const allSelected = total === person.face_count;
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set<string>());
  const [near, setNear] = useState<ReadonlySet<string>>(EMPTY_KEYS);
  const [focus, setFocus] = useState<BatchFocus>({ group: 0, face: 0 });
  const [dismissing, setDismissing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const confirmRef = useRef<HTMLButtonElement>(null);
  const acceptRef = useRef<HTMLButtonElement>(null);
  const confirmTextId = useId();
  const groupsRef = useRef<HTMLDivElement>(null);
  const viewed = useViewedFacePreviews(groupsRef, shown);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const headingId = useId();
  const hintId = useId();
  const reasonId = useId();
  const conflictId = useId();
  // While a (partial) accept of this person is written, the card stays but cannot be changed.
  const saving = Boolean(state.progress[person.person_id]);
  const disabled = busy || dismissing || saving;
  const canAccept = !disabled && total > 0 && blocking.size === 0;
  const reason = busy
    ? "Eine andere Änderung wird gespeichert."
    : saving
      ? "Die Zuordnung wird gespeichert …"
      : !total
        ? "Wähle mindestens ein Gesicht aus."
        : blocking.size
          ? "Passe die markierte Auswahl an."
          : undefined;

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
  const canAcceptViewed = !disabled && viewedSelected > 0 && blocking.size === 0;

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

  // Faces the reviewer has not seen (groups never on screen, hidden behind „weitere anzeigen“, not loaded):
  // accepting them blind needs a second, explicit step.
  const unseenSelected = total - viewedSelected;
  const needsConfirm =
    unseenSelected >= UNSEEN_CONFIRM_MIN ||
    (unseenSelected >= UNSEEN_CONFIRM_FLOOR && unseenSelected >= total * UNSEEN_CONFIRM_SHARE);
  const confirmVisible = confirming && needsConfirm && canAccept;

  useEffect(() => {
    if (confirming && !(needsConfirm && canAccept)) setConfirming(false);
  }, [canAccept, confirming, needsConfirm]);
  useEffect(() => {
    if (!confirmVisible) return;
    confirmRef.current?.focus();
    confirmRef.current?.closest("[data-batch-confirm]")?.scrollIntoView({ block: "nearest" });
  }, [confirmVisible]);

  const accept = (scope: "all" | "viewed" = "all") => {
    if (!(scope === "all" ? canAccept : canAcceptViewed)) return;
    setConfirming(false);
    batch.accept(person.person_id, scope, viewedFaces);
  };
  /** Main action and Enter shortcut: unseen faces in bulk are never assigned silently. */
  const requestAccept = () => {
    if (!canAccept) return;
    if (needsConfirm) setConfirming(true);
    else accept("all");
  };
  const cancelConfirm = () => {
    setConfirming(false);
    acceptRef.current?.focus();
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
    if (target.closest("[data-batch-confirm]")) {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        cancelConfirm();
      }
      return;
    }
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
      requestAccept();
    }
  };

  const toggleFace = React.useCallback(
    (faceId: number) => toggleFaceOf(person.person_id, faceId),
    [person.person_id, toggleFaceOf],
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
        <h2 id={headingId} tabIndex={-1} data-batch-heading>
          {headline(person.face_count, person.group_count, name)}
        </h2>
        <p id={hintId} className="person-batch-card__hint">
          Alle Gesichter sind ausgewählt. Klicke ein Gesicht oder drücke die Leertaste, um es
          abzuwählen.
          <span>
            {" "}
            <kbd>X</kbd> wählt die Gruppe ab, <kbd>J</kbd>/<kbd>K</kbd> springen zur nächsten oder
            vorigen Gruppe,
            <kbd>Enter</kbd> ordnet die Auswahl zu.
          </span>
        </p>
        <button
          type="button"
          className="person-batch-card__skiplink"
          onClick={() => focusTile({ group: focusGroup, face: focusFaceIndex })}
        >
          Zu den Gesichtern
        </button>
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
        {confirmVisible && (
          <div
            role="group"
            aria-label="Zuordnung bestätigen"
            data-batch-confirm
            className="person-batch-card__confirm"
          >
            <p id={confirmTextId}>
              {number(unseenSelected)} von {number(total)} {total === 1 ? "Gesicht" : "Gesichtern"}{" "}
              hast du noch nicht gesehen.
              <span className="person-batch-card__why">
                {" "}
                Sie liegen weiter unten, hinter „weitere anzeigen“ oder in Gruppen, die noch nicht
                geladen sind.
              </span>
            </p>
            <button
              ref={confirmRef}
              type="button"
              className="primary-button"
              aria-describedby={confirmTextId}
              disabled={!canAcceptViewed}
              onClick={() => accept("viewed")}
            >
              Nur gesehene zuordnen ({facesLabel(viewedSelected)})
            </button>
            <button
              type="button"
              className="secondary-button"
              aria-describedby={confirmTextId}
              onClick={() => accept("all")}
            >
              Alle {number(total)} zuordnen
            </button>
            <button type="button" className="secondary-button" onClick={cancelConfirm}>
              Zurück
            </button>
          </div>
        )}
        <button
          ref={acceptRef}
          type="button"
          className="primary-button"
          disabled={!canAccept}
          aria-keyshortcuts="Enter"
          aria-describedby={reason ? reasonId : blocking.size ? conflictId : undefined}
          onClick={requestAccept}
        >
          {!total
            ? "Gesichter zuordnen"
            : allSelected && total > 1
              ? `Alle ${facesLabel(total)} „${name}“ zuordnen`
              : `${facesLabel(total)} „${name}“ zuordnen`}
        </button>
        {unseenSelected > 0 && (
          <button
            type="button"
            className="secondary-button"
            disabled={!canAcceptViewed}
            title="Ordnet nur die Gesichter zu, die du gesehen hast. Die übrigen bleiben Vorschläge und die Karte bleibt stehen."
            aria-label={`Nur gesehene zuordnen (${facesLabel(viewedSelected)})`}
            onClick={() => accept("viewed")}
          >
            <span className="person-batch-card__long">
              Nur gesehene zuordnen ({facesLabel(viewedSelected)})
            </span>
            <span className="person-batch-card__short" aria-hidden="true">
              Nur gesehene ({number(viewedSelected)})
            </span>
          </button>
        )}
        <button
          type="button"
          className="secondary-button"
          disabled={disabled || excludedFaces.length === 0}
          title="Dauerhaft: Die abgewählten Gesichter werden dieser Person nicht mehr vorgeschlagen. Das steht nicht im Änderungsverlauf; im Profil der Person kannst du es wieder aufheben."
          onClick={async () => {
            setDismissing(true);
            try {
              await batch.dismissExcluded(person.person_id);
            } finally {
              setDismissing(false);
            }
          }}
        >
          Nicht diese Person{excludedFaces.length > 0 && ` (${facesLabel(excludedFaces.length)})`}
        </button>
        <button
          type="button"
          className="person-batch-card__skip"
          disabled={dismissing}
          onClick={() => batch.skip(person.person_id)}
        >
          Überspringen
        </button>
        <p role="status">
          {moreGroups ? (
            <>
              <span className="person-batch-card__long">
                {number(total)} von {number(person.face_count)} Gesichtern ausgewählt, davon{" "}
                {number(unloadedFaces)} in Gruppen, die noch nicht geladen sind
                {unseenSelected > unloadedFaces &&
                  ` · ${number(unseenSelected)} noch nicht gesehen`}
                {unavailableCount > 0 && ` · ${number(unavailableCount)} ohne Vorschau`}
                {` · ${number(person.groups.length)} von ${number(person.group_count)} Gruppen geladen`}
              </span>
              <span className="person-batch-card__short">
                {number(total)} ausgewählt · {number(unseenSelected)} noch nicht gesehen
              </span>
            </>
          ) : (
            <span>
              {number(selected.length)} {ofLoadedFaces(loadedFaces)} ausgewählt
              {unseenSelected > 0 && ` · ${number(unseenSelected)} noch nicht gesehen`}
              {unavailableCount > 0 && ` · ${number(unavailableCount)} ohne Vorschau`}
            </span>
          )}
          {reason && (
            <span id={reasonId} className="review-action-reason">
              {reason}
            </span>
          )}
          {unseenSelected > 0 && (
            <span className="review-action-reason person-batch-card__explain">
              Die Hauptschaltfläche ordnet auch Gesichter zu, die du noch nicht gesehen hast (weiter
              unten, hinter „weitere anzeigen“ oder in noch nicht geladenen Gruppen); bei vielen
              fragt Face Manager vorher nach.{moreGroups && " Weitere Gruppen laden beim Scrollen."}
            </span>
          )}
          {excludedFaces.length > 0 && (
            <span className="review-action-reason person-batch-card__explain">
              Abgewählte Gesichter bleiben Vorschläge, bis du „Nicht diese Person“ wählst. Das gilt
              dauerhaft und steht nicht im Änderungsverlauf; im Profil der Person kannst du es unter
              „Abgelehnte Vorschläge“ wieder aufheben.
            </span>
          )}
          {unavailableCount > 0 && (
            <button
              type="button"
              className="person-batch-card__skip"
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
        </p>
      </footer>
    </section>
  );
};

const PersonBatchReview: React.FC<Props> = ({
  batch,
  busy,
  personScoped,
  onOpenFace,
  onShowGroups,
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
            <button type="button" className="secondary-button" onClick={onShowGroups}>
              Einzelne Gruppen prüfen
            </button>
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
            <button type="button" className="secondary-button" onClick={onShowGroups}>
              Einzelne Gruppen prüfen
            </button>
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
