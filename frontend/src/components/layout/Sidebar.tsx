import React, { useEffect, useRef, useState } from "react";
import type { AppPage } from "../../App";
import { navigationHash } from "../../utils/navigation";
import { useBoundedPanel } from "./useBoundedPanel";
import { PRIMARY_ITEMS, SECONDARY_ITEMS } from "./workspaceDestinations";

type NavItem = (typeof PRIMARY_ITEMS)[number] | (typeof SECONDARY_ITEMS)[number];

const Sidebar: React.FC<{
  page: AppPage;
  onChangePage: (p: AppPage) => void;
  onShowReleaseNotes?: () => void;
  onShowUpdate?: () => void;
}> = ({ page, onChangePage, onShowReleaseNotes, onShowUpdate }) => {
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef<HTMLButtonElement>(null);
  const secondaryRef = useRef<HTMLDivElement>(null);
  const additionalRef = useRef<HTMLDivElement>(null);
  useBoundedPanel(moreOpen, moreRef, additionalRef);
  const secondaryPage = SECONDARY_ITEMS.find((item) => item.page === page);

  useEffect(() => {
    if (!moreOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !secondaryRef.current?.contains(event.target)) {
        setMoreOpen(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [moreOpen]);

  const openPage = (item: NavItem) => {
    if (moreOpen && SECONDARY_ITEMS.includes(item)) moreRef.current?.focus();
    setMoreOpen(false);
    onChangePage(item.page);
  };

  const renderItem = (item: NavItem) => (
    <a
      key={item.page}
      data-help-anchor={
        item.page === "review"
          ? "nav-people"
          : item.page === "map"
            ? "nav-map"
            : item.page === "settings"
              ? "nav-settings"
              : undefined
      }
      href={navigationHash(
        item.page === "review" ? { page: "review", reviewView: "directory" } : { page: item.page },
      )}
      className={`neon-card${page === item.page ? " neon-card--active" : ""}`}
      aria-current={page === item.page ? "page" : undefined}
      aria-label={item.label}
      title={item.hint}
      onClick={(event) => {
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
        openPage(item);
      }}
    >
      <span aria-hidden="true">{item.icon}</span>
      <strong>{item.label}</strong>
    </a>
  );

  return (
    <aside className={`sidebar workflow-sidebar${moreOpen ? " workflow-sidebar--expanded" : ""}`}>
      <div className="sidebar__header">
        <img
          className="sidebar__brand-mark"
          src="/favicon.svg"
          alt=""
          width={36}
          height={36}
          aria-hidden="true"
        />
        <div className="sidebar__brand-copy">
          <div className="sidebar__title">Face Manager</div>
          <div className="sidebar__brand-meta">
            {onShowReleaseNotes ? (
              <button
                type="button"
                className="sidebar__version"
                title="Änderungsprotokoll anzeigen"
                onClick={onShowReleaseNotes}
              >
                v{__APP_VERSION__}
              </button>
            ) : (
              <span className="sidebar__version" title="Installierte Version">
                v{__APP_VERSION__}
              </span>
            )}
            {onShowUpdate && (
              <button
                type="button"
                className="sidebar__update-button"
                onClick={onShowUpdate}
                title="Verfügbares Update anzeigen"
              >
                <span aria-hidden="true" />
                Update
              </button>
            )}
          </div>
        </div>
      </div>

      <nav className="sidebar__nav workflow-sidebar__nav" aria-label="Hauptnavigation">
        <div className="sidebar__section-label">Bibliothek</div>
        {PRIMARY_ITEMS.map(renderItem)}
        <div
          className="workflow-sidebar__secondary"
          ref={secondaryRef}
          onKeyDown={(event) => {
            if (!moreOpen || event.key !== "Escape") return;
            event.preventDefault();
            setMoreOpen(false);
            moreRef.current?.focus();
          }}
        >
          <button
            ref={moreRef}
            data-help-anchor="nav-more"
            type="button"
            className={`neon-card workflow-sidebar__more${secondaryPage ? " neon-card--active" : ""}`}
            aria-expanded={moreOpen}
            aria-controls="additional-navigation"
            aria-label={secondaryPage ? `Mehr, aktuelle Ansicht: ${secondaryPage.label}` : "Mehr"}
            onClick={() => setMoreOpen((open) => !open)}
          >
            <span aria-hidden="true">···</span>
            <strong>Mehr</strong>
          </button>
          <div
            id="additional-navigation"
            className="workflow-sidebar__additional"
            ref={additionalRef}
          >
            <div className="sidebar__section-label">Werkzeuge</div>
            {SECONDARY_ITEMS.map(renderItem)}
            <div className="workflow-sidebar__compact-info">
              {onShowReleaseNotes ? (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    moreRef.current?.focus();
                    setMoreOpen(false);
                    onShowReleaseNotes();
                  }}
                >
                  Face Manager {__APP_VERSION__}
                </button>
              ) : (
                <span>Face Manager {__APP_VERSION__}</span>
              )}
              {onShowUpdate && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    moreRef.current?.focus();
                    setMoreOpen(false);
                    onShowUpdate();
                  }}
                >
                  Update verfügbar
                </button>
              )}
            </div>
          </div>
        </div>
      </nav>
    </aside>
  );
};

export default Sidebar;
