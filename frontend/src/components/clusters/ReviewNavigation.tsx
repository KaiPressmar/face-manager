import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { formatCount } from "../../utils/germanFormatting";
import { navigationHash } from "../../utils/navigation";
import "./review-navigation.css";

/** The review areas the tab bar can open. */
export type ReviewNavigationTarget = "directory" | "suggestions" | "open" | "assignments" | "people" | "archive";

/** A tab count: a number, `null` while it is loading, or left out to show no count at all. */
export type ReviewNavigationCount = number | null;

interface Props {
  /** The area that is shown now; it carries `aria-current="page"`. */
  current: ReviewNavigationTarget | "shared" | null;
  counts?: Partial<Record<"suggestions" | "open" | "archive", ReviewNavigationCount>>;
  sharedLibraryConfigured?: boolean;
  /** Width decision of the page; measured from the bar itself when left out. */
  narrow?: boolean;
  /** Extra controls at the end of the secondary areas, such as saved filters. */
  extra?: ReactNode;
  onSelect: (target: ReviewNavigationTarget) => void;
}

const NARROW_WIDTH = 600;

/** Count placeholder while loading: screen readers hear „wird geladen“, not the glyph (it stays out of the tab name). */
export const loadingCount = <><b aria-hidden="true">…</b><span className="review-nav-busy">wird geladen</span></>;

/**
 * Tab bar of „Gesichter prüfen“ („Prüfbereiche“). Shared by the review page and „Auffällige
 * Zuordnungen“, so every area can be reached from every other one with one click.
 */
export default function ReviewNavigation({ current, counts, sharedLibraryConfigured, narrow, extra, onSelect }: Props) {
  const navRef = useRef<HTMLElement>(null);
  const [measuredNarrow, setMeasuredNarrow] = useState(() => window.innerWidth <= NARROW_WIDTH);
  useLayoutEffect(() => {
    // The bar is a block that spans its container, so its own width is the width available.
    const container = narrow === undefined ? navRef.current : null;
    if (!container) return;
    const update = () => {
      if (container.clientWidth) setMeasuredNarrow(container.clientWidth <= NARROW_WIDTH);
    };
    const observer = new ResizeObserver(update);
    update();
    observer.observe(container);
    return () => observer.disconnect();
  }, [narrow]);
  const isNarrow = narrow ?? measuredNarrow;

  const tab = (target: ReviewNavigationTarget, label: string, helpAnchor?: string) => {
    const hasCount = counts !== undefined && target in counts;
    const count = counts?.[target as keyof typeof counts];
    const loading = hasCount && count === null;
    return <button type="button" key={target} data-help-anchor={helpAnchor}
      aria-current={current === target ? "page" : undefined}
      aria-busy={loading || undefined} onClick={() => onSelect(target)}>
      {label}{hasCount && <> {loading ? loadingCount : <b>{formatCount(count ?? 0)}</b>}</>}
    </button>;
  };

  const secondary = <div className="person-review-navigation__secondary">
    {tab("assignments", "Auffällige Zuordnungen")}
    {tab("people", "Alle Zuordnungen")}
    {tab("archive", "Aussortiert")}
    {sharedLibraryConfigured && <a aria-current={current === "shared" ? "page" : undefined}
      href={navigationHash({ page: "review", reviewView: "shared" })}>Abgleich prüfen</a>}
    {extra}
  </div>;
  const secondaryLabel = current === "shared" ? "Abgleich"
    : current === "archive" ? "Aussortiert"
    : current === "people" ? "Alle Zuordnungen"
    : current === "assignments" ? "Auffällige Zuordnungen" : undefined;

  return (
    <nav ref={navRef} className="person-review-navigation" data-narrow={isNarrow || undefined} aria-label="Prüfbereiche">
      <div className="person-review-navigation__primary">
        {tab("directory", "Personenverzeichnis")}
        {tab("suggestions", "Vorschläge", "suggestions")}
        {tab("open", "Ohne Namen", "unnamed")}
      </div>
      {isNarrow ? <details className="person-review-navigation__more">
        <summary>{secondaryLabel ?? "Weitere Prüfbereiche"}</summary>
        {secondary}
      </details> : secondary}
    </nav>
  );
}
