import { WinterScene } from "./WinterScene";
import { useTheme } from "../../theme/ThemeContext";
import { preloadWorkspace } from "./workspaceModules";
import { Icon } from "../shared/Icon";
import React, { useEffect, useRef, useState } from "react";
import type { AppPage } from "../../App";
import { navigationHash } from "../../utils/navigation";
import { useBoundedPanel } from "./useBoundedPanel";
import {
  COLLECTION_ITEM,
  MANAGEMENT_ITEMS,
  PRIMARY_ITEMS,
  SECONDARY_ITEMS,
} from "./workspaceDestinations";

type NavItem = (typeof PRIMARY_ITEMS)[number] | (typeof SECONDARY_ITEMS)[number];

const Sidebar: React.FC<{
  page: AppPage;
  onChangePage: (p: AppPage) => void;
  onShowReleaseNotes?: () => void;
  onShowUpdate?: () => void;
}> = ({ page, onChangePage, onShowReleaseNotes, onShowUpdate }) => {
  const { holidayLook, snowPaused } = useTheme();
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
      onPointerEnter={() => preloadWorkspace(item.page, "directory")}
      onFocus={() => preloadWorkspace(item.page, "directory")}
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
      <span aria-hidden="true">
        <Icon name={item.icon} size={20} />
      </span>
      <strong>{item.label}</strong>
    </a>
  );

  return (
    <aside
      id="workspace-sidebar"
      className={`sidebar workflow-sidebar${moreOpen ? " workflow-sidebar--expanded" : ""}`}
    >
      {holidayLook && (
        <span className="winter-flurries" data-paused={snowPaused} aria-hidden="true" />
      )}
      <div className="sidebar__header">
        {holidayLook && (
          <svg className="winter-cap" aria-hidden="true" viewBox="0 0 42 27">
            <path d="M4 20Q11 -5 26 3Q36 9 38 19L27 12L30 20Z" fill="#d62c43" />
            <path d="M17 7Q21 0 28 5L37 17Q27 8 25 15Z" fill="#ae2035" />
            <path
              d="M5 21Q18 17 30 21"
              stroke="#d6e5ed"
              strokeWidth="7"
              strokeLinecap="round"
              fill="none"
            />
            <path
              d="M5 20Q18 16 30 20"
              stroke="#fff"
              strokeWidth="5"
              strokeLinecap="round"
              fill="none"
            />
            <circle cx="37" cy="18" r="4.3" fill="white" />
          </svg>
        )}
        <img
          className="sidebar__brand-mark"
          src="/favicon.svg"
          alt=""
          width={36}
          height={36}
          aria-hidden="true"
        />
        {onShowReleaseNotes && (
          <button
            type="button"
            className="sidebar__rail-info"
            aria-label="Änderungsprotokoll anzeigen"
            title={`Face Manager ${__APP_VERSION__} · Änderungsprotokoll`}
            onClick={onShowReleaseNotes}
          />
        )}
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
          onBlur={(event) => {
            if (
              moreOpen &&
              event.relatedTarget &&
              !event.currentTarget.contains(event.relatedTarget)
            )
              setMoreOpen(false);
          }}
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
            <span aria-hidden="true">
              <Icon name="more" />
            </span>
            <strong>Mehr</strong>
          </button>
          <div
            id="additional-navigation"
            className="workflow-sidebar__additional"
            ref={additionalRef}
          >
            {renderItem(COLLECTION_ITEM)}
            <div className="sidebar__section-label sidebar__management">Verwaltung</div>
            {MANAGEMENT_ITEMS.map(renderItem)}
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
      {holidayLook && (
        <div className="winter-landscape">
          <WinterScene />
        </div>
      )}
    </aside>
  );
};

export default Sidebar;
