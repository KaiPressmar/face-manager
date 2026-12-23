import {
  SECTION_BATCH_SIZE,
  SECTION_LEAD,
  SECTION_MAX,
  clampSectionRange,
  type SectionRange,
} from "./sectionWindow";

/** Subgroup cards of one person that are in the DOM initially. */
export const PERSON_CLUSTER_WINDOW = SECTION_MAX;

export const initialPersonClusterRange = (total: number): SectionRange => ({
  start: 0,
  end: Math.min(Math.max(0, total), PERSON_CLUSTER_WINDOW),
});

/**
 * Keeps the active subgroup inside the window. A nearby one extends it (never
 * beyond the maximum); a far one starts a fresh window just above it.
 */
export function personRangeAroundActive(
  range: SectionRange,
  total: number,
  activeIndex: number,
): SectionRange {
  const current = clampSectionRange(range, total);
  if (activeIndex < 0 || activeIndex >= total) return current;
  if (activeIndex >= current.start && activeIndex < current.end) return current;
  const start = Math.min(current.start, Math.max(0, activeIndex - SECTION_LEAD));
  const end = Math.max(current.end, activeIndex + 1);
  if (end - start <= PERSON_CLUSTER_WINDOW) return { start, end };
  const freshStart = Math.max(0, activeIndex - SECTION_LEAD);
  return {
    start: freshStart,
    end: Math.min(total, freshStart + Math.max(SECTION_BATCH_SIZE, PERSON_CLUSTER_WINDOW)),
  };
}
