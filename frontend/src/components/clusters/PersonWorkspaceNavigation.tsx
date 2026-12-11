import type { MouseEvent } from "react";
import { navigationHash } from "../../utils/navigation";
import "./person-workspace-navigation.css";

const sections = [
  ["directory", "Fotos"],
  ["suggestions", "Vorschläge"],
  ["assignments", "Prüfhinweise"],
  ["people", "Gesichter korrigieren"],
] as const;

type PersonSection = typeof sections[number][0];
type PersonDestination = { reviewView: PersonSection; personId?: number };

export default function PersonWorkspaceNavigation({ personId, section, onNavigate }: {
  personId: number;
  section: PersonSection;
  onNavigate: (target: PersonDestination) => void;
}) {
  function follow(event: MouseEvent<HTMLAnchorElement>, target: PersonDestination) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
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
      <a className="person-workspace-navigation__parent"
        href={navigationHash({ page: "review", reviewView: "directory" })}
        onClick={(event) => follow(event, { reviewView: "directory" })}>Alle Personen</a>
      <ul className="person-workspace-navigation__sections">
        {sections.map(([view, label]) => (
          <li key={view}>
            <a id={`person-${personId}-section-${view}`}
              href={navigationHash({ page: "review", reviewView: view, personId })}
              aria-current={section === view ? "page" : undefined}
              onClick={(event) => follow(event, { reviewView: view, personId })}>{label}</a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
