/**
 * What "Auffällige Gruppen" says about the faces a person's groups are compared
 * with (#294-7), and the two-phase publication of the outliers (#317 B12d).
 * Pure logic: no React, no network.
 */
import type { AssignmentReviewFace } from "./api";
import {
  assignmentOrigin,
  type OutlierGroup,
  type OutlierGroupFace,
  type OutlierGroupPage,
  type PersonOutlierPage,
} from "./personOutliers";

export interface ConfirmableFace extends OutlierGroupFace {
  /** False when confirming it as a reference would overwrite another decision (a rejection, another person's reference). */
  can_confirm?: boolean;
}

/** The faces the groups were compared with ("als typisch verwendet"). */
export interface OutlierCore {
  face_count: number;
  /** Whether a confirmed reference decided the choice; otherwise the largest part of the person won. */
  confirmed: boolean;
  /** References confirmed now among the person's faces outside the flagged groups. */
  confirmed_face_count: number;
  /** The faces closest to the core's centre. */
  preview_faces: ConfirmableFace[];
}

export type CoreOutlierGroup = OutlierGroup & {
  larger_than_core?: boolean;
  faces: ConfirmableFace[];
};

export interface CoreOutlierGroupPage extends Omit<OutlierGroupPage, "items"> {
  items: CoreOutlierGroup[];
  core?: OutlierCore | null;
  /** The proposals are published, the unusual faces are still being ranked. */
  outliers_pending?: boolean;
}

export type RankedOutlierPage = PersonOutlierPage & {
  outliers_pending?: boolean;
  core_confirmed?: boolean | null;
};

/** „Das ist {Name}“ confirms at most this many faces, the most central first. */
export const REFERENCE_CONFIRM_LIMIT = 12;

/** Thumbnails of the core card. */
export const CORE_PREVIEW_COUNT = 6;

export const OUTLIERS_PENDING_TEXT = "Die Reihenfolge wird noch berechnet …";

/** Faces to confirm: in the given order (most central first), not yet confirmed, and never one a decision rules out. */
export function referenceCandidates(
  faces: readonly ConfirmableFace[],
  limit = REFERENCE_CONFIRM_LIMIT,
): ConfirmableFace[] {
  return faces
    .filter((face) => face.can_confirm === true && !face.is_confirmed)
    .slice(0, Math.max(0, limit));
}

/** The shape the reference endpoint compares against the stored assignment before it writes. */
export function referenceFaces(
  faces: readonly ConfirmableFace[],
  person: { id: number; name: string },
): AssignmentReviewFace[] {
  return faces.map((face) => ({
    face_id: face.face_id,
    image_id: face.image_id,
    cluster_id: face.cluster_id,
    person_id: person.id,
    person_name: person.name,
    review_status: "active",
    assignment_origin: assignmentOrigin({
      provenance: face.provenance ?? (face.is_manual ? "manual" : null),
    }),
    is_trusted: face.is_confirmed,
  }));
}

/** No face of the person is confirmed: which side is typical was only guessed from the sizes. */
export function coreIsGuess(
  core: OutlierCore | null | undefined,
  groups: readonly Pick<OutlierGroup, "contains_confirmed">[],
): core is OutlierCore {
  return (
    !!core &&
    !core.confirmed &&
    core.confirmed_face_count === 0 &&
    !groups.some((group) => group.contains_confirmed)
  );
}

const faceCount = (count: number) =>
  `${count.toLocaleString("de-DE")} ${count === 1 ? "Gesicht" : "Gesichter"}`;

export function coreHint(personName: string, core: Pick<OutlierCore, "face_count">): string {
  return (
    `Für ${personName} ist noch kein Gesicht als Referenz bestätigt. Als typisch gilt deshalb die größte Gruppe ` +
    `(${faceCount(core.face_count)}, Beispiele unten). Zeigt sie jemand anderen, bestätige die richtige Gruppe mit „Das ist ${personName}“.`
  );
}

/** A flagged group outgrows the guessed core: the guess may well be the wrong side. */
export const hintEmphasised = (groups: readonly Pick<CoreOutlierGroup, "larger_than_core">[]) =>
  groups.some((group) => group.larger_than_core === true);

export function referenceFeedback(count: number): string {
  return `${faceCount(count)} als Referenz bestätigt. Die Einordnung wird neu berechnet …`;
}

export const confirmLabel = (personName: string) => `Das ist ${personName}`;

/** Accessible name of a confirm button: what it does and how many faces it takes. */
export function confirmDescription(
  personName: string,
  count: number,
  scope: "group" | "core",
): string {
  if (scope === "core") {
    return `Das ist ${personName}: ${count.toLocaleString("de-DE")} als typisch verwendete${count === 1 ? "s Gesicht" : " Gesichter"} als Referenz bestätigen`;
  }
  return `Das ist ${personName}: ${faceCount(count)} dieser Gruppe als Referenz bestätigen`;
}
