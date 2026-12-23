import { preloadWorkspace } from "../layout/workspaceModules";
import { useReviewTotals, type ReviewCount, type ReviewTotals } from "./useReviewTotals";
import { navigationHash } from "../../utils/navigation";
import { REVIEW_TERMS } from "../shared/reviewTerms";
import { SectionNavigation } from "../shared/SectionNavigation";
import ReviewPlaceholder from "./ReviewPlaceholder";
import "./review-navigation.css";

const destinations = {
  directory: "Alle Personen",
  suggestions: REVIEW_TERMS.suggestions.label,
  open: "Ohne Namen",
  assignments: REVIEW_TERMS.possibleErrors.label,
  archive: REVIEW_TERMS.archive.label,
  shared: "Abgleich prüfen",
  people: "Alle Zuordnungen",
};
const sectionIcons = {
  directory: "people",
  suggestions: "suggestion",
  open: "unknown",
  assignments: "inspect",
  archive: "archive",
  shared: "check",
  people: "user",
} as const;
type Destination = keyof typeof destinations;
export type ReviewNavigationTarget = Exclude<Destination, "shared">;

interface Props {
  current: Destination;
  /** A missing value means the source does not report this total. Null means loading. */
  counts?: ReviewTotals;
  loading?: boolean;
  sharedLibraryConfigured?: boolean;
  onSelect: (target: ReviewNavigationTarget) => void;
}

const helpAnchor = (target: Destination) =>
  target === "suggestions" ? "suggestions" : target === "open" ? "unnamed" : undefined;

const countLabels: Partial<Record<Destination, string>> = {
  suggestions: "Gruppen mit Namensvorschlag",
  open: "Offene Gesichtsgruppen",
  directory: "Benannte Personen",
  assignments: "Offene Hinweise der abgeschlossenen Prüfung",
  archive: "Aussortierte Gesichter",
};

/** Keep the same heading and usable section links while a lazy workspace loads. */
export function ReviewLoading(props: Props) {
  return (
    <section className="review-loading">
      <header>
        <h1 tabIndex={-1} data-workspace-entry-heading>
          Personen
        </h1>
      </header>
      <ReviewNavigation {...props} loading />
      <ReviewPlaceholder portraits={props.current === "directory"} toolbar>
        Bereich wird geladen …
      </ReviewPlaceholder>
    </section>
  );
}

/** The same ordered destinations on every library-wide people page. */
export default function ReviewNavigation({
  current,
  counts,
  loading,
  sharedLibraryConfigured,
  onSelect,
}: Props) {
  const totals: Partial<Record<Destination, ReviewCount>> = useReviewTotals(
    current,
    counts,
    loading,
  );
  const targets = (Object.keys(destinations) as Destination[]).filter((target) => {
    if (target === "shared") return sharedLibraryConfigured || current === target;
    // Old bookmarks can still open the legacy cross-person editor.
    return target !== "people" || current === target;
  });

  return (
    <SectionNavigation
      label="Prüfbereiche"
      switchLabel="Prüfbereich wechseln"
      className="person-review-navigation"
      current={current}
      threshold={874 + (targets.length - 5) * 145}
      options={targets.map((target) => ({
        value: target,
        onIntent: () => preloadWorkspace("review", target),
        label: destinations[target],
        icon: sectionIcons[target],
        anchor: helpAnchor(target),
        count: totals[target],
        countLabel:
          totals[target] === "–"
            ? target === "assignments"
              ? "Noch kein vollständiges Prüfergebnis verfügbar"
              : "Anzahl nicht verfügbar"
            : countLabels[target],
        href:
          target === "shared"
            ? navigationHash({ page: "review", reviewView: "shared" })
            : undefined,
      }))}
      onChange={(target) => {
        if (target !== "shared") onSelect(target);
      }}
    />
  );
}
