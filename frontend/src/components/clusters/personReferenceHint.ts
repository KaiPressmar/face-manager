import type { PersonBatchReferences } from "../../utils/api";

/** Why a person gets no single-face proposals; null when the voting faces suffice or the numbers are unknown. */
export function personReferenceHint(
  references: PersonBatchReferences | null | undefined,
  name: string,
  groupSuggestionCount: number,
): string | null {
  if (!references || references.captures >= references.needed) return null;
  const hint =
    `Für Einzelvorschläge braucht Face Manager mindestens ${references.needed} Gesichter von ${name} ` +
    `aus verschiedenen Aufnahmen (bisher ${references.captures}; Kopien und Serienbilder zählen einmal).`;
  return groupSuggestionCount > 0
    ? `${hint} Passende Gruppen findest du unter „Einzelne Gruppen“.`
    : hint;
}
