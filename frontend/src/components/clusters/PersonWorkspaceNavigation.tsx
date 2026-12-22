import type { MouseEvent } from "react";
import type { ReviewView } from "../../utils/navigation";
import { navigationHash } from "../../utils/navigation";
import { REVIEW_TERMS } from "../shared/reviewTerms";
import "./person-workspace-navigation.css";

const sections = [
  ["directory", "Fotos"],
  ["suggestions", "Vorschläge"],
  ["assignments", REVIEW_TERMS.toReview.label],
  ["outliers", REVIEW_TERMS.leastCertainFirst.label],
  ["people", "Gesichter korrigieren"],
] as const;

/** "outliers" is a mode of the assignment review, shown as its own area of the person. */
export type PersonSection = (typeof sections)[number][0];
type PersonDestination = { reviewView: ReviewView; personId?: number; assignmentMode?: "outliers" };

const destination = (view: PersonSection, personId?: number): PersonDestination =>
  view === "outliers"
    ? { reviewView: "assignments", personId, assignmentMode: "outliers" }
    : { reviewView: view, personId };

export default function PersonWorkspaceNavigation({
  personId,
  section,
  onNavigate,
}: {
  personId: number;
  section: PersonSection;
  onNavigate: (target: PersonDestination) => void;
}) {
  function follow(event: MouseEvent<HTMLAnchorElement>, target: PersonDestination) {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    event.preventDefault();
    if (window.location.hash === event.currentTarget.hash) return;

    const link = event.currentTarget;
    const scrollPane = link.closest<HTMLElement>(".page-content");
    link.focus({ preventScroll: true });
    onNavigate(target);
    if (target.personId !== undefined) scrollPane?.scrollTo({ top: 0 });
  }

  return (
    <nav className="person-workspace-navigation" aria-label="Bereiche der Person">
      <a
        className="person-workspace-navigation__parent"
        href={navigationHash({ page: "review", reviewView: "directory" })}
        onClick={(event) => follow(event, { reviewView: "directory" })}
      >
        Alle Personen
      </a>
      <ul className="person-workspace-navigation__sections">
        {sections.map(([view, label]) => (
          <li key={view}>
            <a
              id={`person-${personId}-section-${view}`}
              href={navigationHash({ page: "review", ...destination(view, personId) })}
              aria-current={section === view ? "page" : undefined}
              onClick={(event) => follow(event, destination(view, personId))}
            >
              {label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
