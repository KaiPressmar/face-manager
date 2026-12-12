const germanNumber = new Intl.NumberFormat("de-DE");

/** A count with German digit grouping, whatever the browser's language: 1493 → „1.493“. */
export function formatCount(count: number): string {
  return germanNumber.format(count);
}

export function countWithLabel(count: number, singular: string, plural: string): string {
  return `${formatCount(count)} ${count === 1 ? singular : plural}`;
}
