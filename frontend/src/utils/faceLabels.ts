interface LabelledFace {
  person_name: string | null;
  review_status?: "active" | "unknown_person" | "not_face";
}

/** Unnamed faces beyond this many get one count chip instead of badges that would sit on top of each other. */
export const UNNAMED_LABEL_LIMIT = 3;

/**
 * Ids of the unnamed faces that a picture shows as one "N Gesichter" chip, or null when
 * there are few enough to label each. Named faces always keep their own badge.
 */
export function collapsedUnnamedFaces(
  faces: { id: number; person_name: string | null }[],
  limit = UNNAMED_LABEL_LIMIT,
): Set<number> | null {
  const unnamed = faces.filter((face) => !face.person_name);
  return unnamed.length > limit ? new Set(unnamed.map((face) => face.id)) : null;
}

/** Maps a person's full name to its short display name. */
export type PersonLabeler = (name: string) => string;

/** Text shown on a face badge. */
export function faceLabelText(face: LabelledFace, labelOf?: PersonLabeler): string {
  if (face.review_status === "unknown_person") return "Als unbekannt aussortiert";
  if (face.review_status === "not_face") return "Kein Gesicht";
  return face.person_name ? (labelOf?.(face.person_name) ?? face.person_name) : "Nicht zugewiesen";
}

interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface FaceLabelPosition {
  left: number;
  top: number;
  width: number;
  compact: boolean;
}

const GAP = 7;
const SPACING = 4;
const clamp = (value: number, limit: number) => Math.max(0, Math.min(value, limit));

/** All coordinates are rendered CSS pixels. Reserve every face up front, then
 * give earlier labels (e.g. the selected person) first choice of space. */
export function placeFaceLabels(
  faces: readonly (Rect & { id: number; labelWidth: number })[],
  width: number,
  height: number,
  labelHeight: number,
): Map<number, FaceLabelPosition> {
  const positions = new Map<number, FaceLabelPosition>();
  const occupied: Rect[] = [...faces];

  for (const face of faces) {
    const center = face.x + face.width / 2;
    let best: FaceLabelPosition | undefined;
    let leastOverlap = Infinity;
    // Keep names close to their faces. Only try a compact icon when neither
    // side has room for a name, even in a staggered row.
    for (const compact of [false, true]) {
      const w = Math.min(width, compact ? labelHeight : face.labelWidth);
      const left = clamp(center - w / 2, width - w);
      for (let lane = 0; lane < 3 && leastOverlap > 0; lane++) {
        const offset = GAP + lane * (labelHeight + SPACING);
        for (const y of [face.y + face.height + offset, face.y - labelHeight - offset]) {
          const top = clamp(y, height - labelHeight);
          let overlap = 0;
          for (const rect of occupied) {
            const dx =
              Math.min(left + w, rect.x + rect.width + SPACING) - Math.max(left, rect.x - SPACING);
            const dy =
              Math.min(top + labelHeight, rect.y + rect.height + SPACING) -
              Math.max(top, rect.y - SPACING);
            if (dx > 0 && dy > 0) overlap += dx * dy;
          }
          if (overlap < leastOverlap) {
            leastOverlap = overlap;
            best = { left, top, width: w, compact };
          }
          if (!overlap) break;
        }
      }
    }
    if (best) {
      positions.set(face.id, best);
      occupied.push({ x: best.left, y: best.top, width: best.width, height: labelHeight });
    }
  }
  return positions;
}
