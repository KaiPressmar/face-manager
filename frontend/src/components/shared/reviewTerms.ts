/**
 * Central wording of the review areas (#321): the visible names and the one-sentence explanations the
 * „?“ buttons (`GlossaryHint`) show. Labels, help topics and the README use the same words; change them
 * here and keep README.md and helpTopics.ts in step.
 */
export interface ReviewTerm {
  /** Visible name of the area or control. */
  label: string;
  /** One or two plain sentences for people without technical background, shown by the „?“ button. */
  explanation?: string;
}

export const REVIEW_TERMS = {
  faceGroup: {
    label: "Gesichtsgruppe",
    explanation:
      "Gesichter, die Face Manager als ähnlich erkannt hat. Meist zeigt eine Gruppe dieselbe Person; " +
      "du gibst ihr einen Namen oder nimmst einzelne Gesichter heraus.",
  },
  suggestions: {
    label: "Vorschläge",
    explanation:
      "Gesichter ohne Namen, die einer deiner Personen ähnlich sehen. Du bestätigst den Vorschlag " +
      "oder wählst ab, was nicht passt.",
  },
  possibleErrors: {
    label: "Mögliche Fehler",
    explanation:
      "Zuordnungen, bei denen Face Manager Zweifel hat, zum Beispiel zwei Gesichter derselben Person " +
      "auf einem Foto. Prüfe sie und korrigiere, was nicht stimmt.",
  },
  /** Person-scoped list of the same findings, in the profile navigation. */
  toReview: {
    label: "Zu prüfen",
    explanation:
      "Mögliche Fehler bei dieser Person, die Face Manager gefunden hat. Prüfe sie und korrigiere, " +
      "was nicht stimmt.",
  },
  allToReview: {
    label: "Alles zu prüfen",
  },
  faceFit: {
    label: "Passt das Gesicht?",
    explanation:
      "Gesichter dieser Person, die am wenigsten zu ihren übrigen Gesichtern passen. " +
      "Oft ist alles richtig; manchmal wurde ein fremdes Gesicht zugeordnet.",
  },
  leastCertainFirst: {
    label: "Unsicherste zuerst",
  },
  archive: {
    label: "Aussortiert",
    explanation:
      "Gesichter, die du als unbekannte Person oder als ‚kein Gesicht‘ abgelegt hast. Sie werden nicht " +
      "mehr vorgeschlagen; mit „Erneut prüfen“ holst du sie zurück.",
  },
  archivedFaces: {
    label: "Aussortierte Gesichter",
  },
  removeFromSelection: {
    label: "Aus der Auswahl nehmen",
    explanation:
      "Markierte Gesichter aus dieser Gruppe entfernen, als unbekannt ablegen oder als ‚kein Gesicht‘ markieren.",
  },
  nameParts: {
    label: "Namensteile prüfen",
    explanation:
      "Face Manager ist nicht sicher, was Vor- und was Nachname ist. Öffne die Person und prüfe die Aufteilung.",
  },
  groupingPrecision: {
    label: "Wie genau soll gruppiert werden?",
    explanation:
      "Weiter rechts („Vorsichtiger trennen“) kommen nur sehr ähnliche Gesichter in eine Gruppe: weniger Fehler, " +
      "aber mehr kleine Gruppen. Weiter links („Mehr zusammenfassen“) entstehen weniger, größere Gruppen mit öfter fremden Gesichtern.",
  },
} as const satisfies Record<string, ReviewTerm>;

export type ReviewTermKey = keyof typeof REVIEW_TERMS;
/** Terms that come with an explanation, i.e. that a „?“ button can explain. */
export type ExplainedTermKey = {
  [Key in ReviewTermKey]: (typeof REVIEW_TERMS)[Key] extends { explanation: string } ? Key : never;
}[ReviewTermKey];

/** „3 Gesichter, die nicht passen könnten“ */
export const facesThatMightNotFit = (count: number) =>
  count === 1
    ? "1 Gesicht, das nicht passen könnte"
    : `${count.toLocaleString("de-DE")} Gesichter, die nicht passen könnten`;
