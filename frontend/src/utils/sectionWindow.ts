/**
 * Window of stacked group cards that is rendered at all. A scope can hold tens
 * of thousands of groups; only a bounded range around the active group (plus
 * whatever the person extended it by) is put into the DOM.
 */
export interface SectionRange {
  /** Index of the first rendered section. */
  start: number;
  /** Index after the last rendered section. */
  end: number;
}

/** Sections added by one "show more" step and rendered initially. */
export const SECTION_BATCH_SIZE = 25;
/** Sections kept above the active one when the window jumps to it. */
export const SECTION_LEAD = 2;
/** Upper bound of rendered sections, however far the window was extended. */
export const SECTION_MAX = 60;

export const initialSectionRange = (): SectionRange => ({ start: 0, end: SECTION_BATCH_SIZE });

export function clampSectionRange(range: SectionRange, total: number): SectionRange {
  const start = Math.min(Math.max(0, range.start), Math.max(0, total));
  const end = Math.min(Math.max(start, range.end), Math.max(0, total));
  return start === range.start && end === range.end ? range : { start, end };
}

/**
 * Makes the active section part of the window. A nearby section extends the
 * window; one that would make it larger than `SECTION_MAX` starts a fresh
 * window right at the active section.
 */
export function rangeAroundActive(
  range: SectionRange,
  total: number,
  activeIndex: number,
): SectionRange {
  if (activeIndex < 0 || activeIndex >= total) return range;
  const current = clampSectionRange(range, total);
  const lead = Math.max(0, activeIndex - SECTION_LEAD);
  const start = Math.min(current.start, lead);
  const end = Math.max(current.end, activeIndex + 1);
  if (start === current.start && end === current.end) return current;
  if (end - start <= SECTION_MAX) return { start, end };
  return { start: lead, end: Math.min(total, lead + SECTION_BATCH_SIZE) };
}

/** One step earlier; the far end gives way when the window would exceed the maximum. */
export function extendRangeUp(range: SectionRange, total: number): SectionRange {
  const current = clampSectionRange(range, total);
  const start = Math.max(0, current.start - SECTION_BATCH_SIZE);
  return { start, end: Math.min(current.end, start + SECTION_MAX) };
}

/** One step later; the near end gives way when the window would exceed the maximum. */
export function extendRangeDown(range: SectionRange, total: number): SectionRange {
  const current = clampSectionRange(range, total);
  const end = Math.min(total, current.end + SECTION_BATCH_SIZE);
  return { start: Math.max(current.start, end - SECTION_MAX), end };
}

export function sameSectionRange(a: SectionRange, b: SectionRange): boolean {
  return a.start === b.start && a.end === b.end;
}
