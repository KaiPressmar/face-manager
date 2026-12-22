import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { formatCount } from "../../utils/germanFormatting";
import { navigationHash } from "../../utils/navigation";
import { useBoundedPanel } from "../layout/useBoundedPanel";
import GlossaryHint from "../shared/GlossaryHint";
import { REVIEW_TERMS } from "../shared/reviewTerms";
import "./review-navigation.css";

/** The review areas the tab bar can open. */
export type ReviewNavigationTarget =
  "directory" | "suggestions" | "open" | "assignments" | "people" | "archive";

/** A tab count: a number, `null` while it is loading, or left out to show no count at all. */
export type ReviewNavigationCount = number | null;

interface Props {
  /** The area that is shown now; it carries `aria-current="page"`. */
  current: ReviewNavigationTarget | "shared" | null;
  counts?: Partial<Record<"suggestions" | "open" | "archive", ReviewNavigationCount>>;
  sharedLibraryConfigured?: boolean;
  /** Width decision of the page; measured from the bar itself when left out. */
  narrow?: boolean;
  /** Extra controls at the end of the bar, such as saved filters. */
  extra?: ReactNode;
  onSelect: (target: ReviewNavigationTarget) => void;
}

const NARROW_WIDTH = 600;

/** Count placeholder while loading: screen readers hear „wird geladen“, not the glyph (it stays out of the tab name). */
export const loadingCount = (
  <>
    <b aria-hidden="true">…</b>
    <span className="review-nav-busy">wird geladen</span>
  </>
);

/** Areas behind „Mehr“: fewer tabs for beginners (#321), the addresses stay the same. */
type MoreTarget = "assignments" | "people" | "shared";

/**
 * Tab bar of „Gesichter prüfen“ („Prüfbereiche“). Shared by the review page and „Mögliche Fehler“, so
 * every area can be reached from every other one with one click (or two, behind „Mehr“).
 */
export default function ReviewNavigation({
  current,
  counts,
  sharedLibraryConfigured,
  narrow,
  extra,
  onSelect,
}: Props) {
  const navRef = useRef<HTMLElement>(null);
  const moreRef = useRef<HTMLButtonElement>(null);
  const morePanelRef = useRef<HTMLDivElement>(null);
  const moreId = useId();
  const [moreOpen, setMoreOpen] = useState(false);
  const [measuredNarrow, setMeasuredNarrow] = useState(() => window.innerWidth <= NARROW_WIDTH);
  useBoundedPanel(moreOpen, moreRef, morePanelRef);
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
  // A chosen area closes the menu; its tab then shows next to „Mehr“.
  useEffect(() => setMoreOpen(false), [current]);
  useEffect(() => {
    if (!moreOpen) return;
    morePanelRef.current?.querySelector<HTMLElement>("button, a")?.focus({ preventScroll: true });
    const dismissOutside = (event: PointerEvent) => {
      if (
        event.target instanceof Node &&
        !moreRef.current?.contains(event.target) &&
        !morePanelRef.current?.contains(event.target)
      )
        setMoreOpen(false);
    };
    document.addEventListener("pointerdown", dismissOutside);
    return () => document.removeEventListener("pointerdown", dismissOutside);
  }, [moreOpen]);

  const select = (target: ReviewNavigationTarget) => {
    setMoreOpen(false);
    onSelect(target);
  };
  const tab = (target: ReviewNavigationTarget, label: string, helpAnchor?: string) => {
    const hasCount = counts !== undefined && target in counts;
    const count = counts?.[target as keyof typeof counts];
    const loading = hasCount && count === null;
    return (
      <button
        type="button"
        key={target}
        data-help-anchor={helpAnchor}
        aria-current={current === target ? "page" : undefined}
        aria-busy={loading || undefined}
        onClick={() => select(target)}
      >
        {label}
        {hasCount && <> {loading ? loadingCount : <b>{formatCount(count ?? 0)}</b>}</>}
      </button>
    );
  };

  const more: [MoreTarget, ReactNode][] = [
    ["assignments", tab("assignments", REVIEW_TERMS.possibleErrors.label)],
    ["people", tab("people", "Alle Zuordnungen")],
  ];
  if (sharedLibraryConfigured)
    more.push([
      "shared",
      <a
        key="shared"
        aria-current={current === "shared" ? "page" : undefined}
        href={navigationHash({ page: "review", reviewView: "shared" })}
        onClick={() => setMoreOpen(false)}
      >
        Abgleich prüfen
      </a>,
    ]);
  // The area shown now stays visible next to „Mehr“, so the reviewer sees where they are. On a phone there is
  // no room for it beside the tabs: „Mehr“ is marked instead and lists it as the current area.
  const currentMore = more.find(([target]) => target === current);
  const shownMore = isNarrow ? undefined : currentMore?.[1];
  const menu = more.filter(([target]) => isNarrow || target !== current).map(([, item]) => item);
  const compactActiveLabel =
    isNarrow && currentMore
      ? currentMore[0] === "assignments"
        ? REVIEW_TERMS.possibleErrors.label
        : currentMore[0] === "people"
          ? "Alle Zuordnungen"
          : "Abgleich prüfen"
      : undefined;

  return (
    <nav
      ref={navRef}
      className="person-review-navigation"
      data-narrow={isNarrow || undefined}
      aria-label="Prüfbereiche"
    >
      <div className="person-review-navigation__primary">
        {tab("directory", "Personenverzeichnis")}
        <span className="person-review-navigation__tab">
          {tab("suggestions", REVIEW_TERMS.suggestions.label, "suggestions")}
          <GlossaryHint term="suggestions" />
        </span>
        {tab("open", "Ohne Namen", "unnamed")}
        <span className="person-review-navigation__tab">
          {tab("archive", REVIEW_TERMS.archive.label)}
          <GlossaryHint term="archive" />
        </span>
      </div>
      <div
        className="person-review-navigation__more"
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setMoreOpen(false);
        }}
        onKeyDown={(event) => {
          if (event.key !== "Escape" || !moreOpen || event.defaultPrevented) return;
          event.preventDefault();
          setMoreOpen(false);
          moreRef.current?.focus();
        }}
      >
        {shownMore}
        {menu.length > 0 && (
          <button
            ref={moreRef}
            type="button"
            className="person-review-navigation__more-toggle"
            aria-label={
              compactActiveLabel
                ? `Mehr Prüfbereiche, geöffnet: ${compactActiveLabel}`
                : "Mehr Prüfbereiche"
            }
            data-current={isNarrow && currentMore ? true : undefined}
            aria-expanded={moreOpen}
            aria-controls={moreId}
            onClick={() => setMoreOpen((open) => !open)}
          >
            {compactActiveLabel ?? "Mehr"}
            <span aria-hidden="true" className="person-review-navigation__chevron" />
          </button>
        )}
        <div
          ref={morePanelRef}
          id={moreId}
          className="person-review-navigation__secondary"
          hidden={!moreOpen}
        >
          {menu}
        </div>
      </div>
      {extra}
    </nav>
  );
}
