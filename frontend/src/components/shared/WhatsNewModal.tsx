import { ActionButton } from "../shared/ActionButton";
import React, { useRef } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import type { ReleaseNotes } from "../../utils/api";

type Variant = "whats-new" | "history";

interface Props {
  releases: ReleaseNotes[];
  variant?: Variant;
  onClose: () => void;
  onShowFullChangelog?: () => void;
  loading?: boolean;
  error?: string;
  onRetry?: () => void;
}

const CATEGORY_ICONS: Record<string, string> = {
  Neu: "+",
  Verbessert: "↑",
  Behoben: "✓",
};

function formatReleaseDate(date: string | null): string | null {
  if (!date) return null;
  return new Intl.DateTimeFormat("de-DE", { dateStyle: "long" }).format(
    new Date(`${date}T00:00:00`),
  );
}

const WhatsNewModal: React.FC<Props> = ({
  releases,
  variant = "whats-new",
  onClose,
  onShowFullChangelog,
  loading = false,
  error,
  onRetry,
}) => {
  const dialogRef = useRef<HTMLElement>(null);
  useModalFocus(dialogRef, onClose);

  const isHistory = variant === "history";
  const multiple = releases.length > 1;
  const latest = releases[0];

  const eyebrow = isHistory ? "Alle Versionen" : "Update installiert";
  const title = isHistory
    ? "Änderungsprotokoll"
    : multiple
      ? "Das ist neu seit deiner letzten Version"
      : `Neu in Face Manager ${latest?.version ?? ""}`.trim();
  const subtitle = isHistory
    ? "Alle veröffentlichten Neuerungen im Überblick."
    : multiple
      ? `Neuerungen aus ${releases.length} Versionen – keine wird übersprungen.`
      : latest
        ? (() => {
            const releaseDate = formatReleaseDate(latest.date);
            return releaseDate ? `Veröffentlicht am ${releaseDate}` : null;
          })()
        : null;

  return (
    <div
      className="modal-backdrop whats-new-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        ref={dialogRef}
        tabIndex={-1}
        className="whats-new-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="whats-new-title"
      >
        <header className="whats-new-modal__header">
          <div>
            <span className="whats-new-modal__eyebrow">{eyebrow}</span>
            <h2 id="whats-new-title">{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <button
            type="button"
            className="modal-close-button"
            onClick={onClose}
            aria-label={isHistory ? "Änderungsprotokoll schließen" : "Versionshinweise schließen"}
          >
            ×
          </button>
        </header>

        <div className="whats-new-modal__content">
          {loading && <p role="status">Änderungsprotokoll wird geladen …</p>}
          {error && (
            <div role="alert">
              <p>{error}</p>
              {onRetry && (
                <button type="button" className="secondary-button" onClick={onRetry}>
                  Erneut versuchen
                </button>
              )}
            </div>
          )}
          {!loading && !error && releases.length === 0 && (
            <p className="whats-new-modal__empty">
              Es sind noch keine veröffentlichten Änderungen vorhanden.
            </p>
          )}
          {releases.map((release) => {
            const releaseDate = formatReleaseDate(release.date);
            // A per-version heading is only useful when several versions share
            // the view; a single "what's new" release already names itself in
            // the modal title.
            const showVersionHeading = isHistory || multiple;
            return (
              <article className="whats-new-release" key={release.version}>
                {showVersionHeading && (
                  <div className="whats-new-release__heading">
                    <h3>Version {release.version}</h3>
                    {releaseDate && <span>{releaseDate}</span>}
                  </div>
                )}
                {release.sections.map((section) => (
                  <section className="whats-new-section" key={section.title}>
                    <h4>
                      <span aria-hidden="true">{CATEGORY_ICONS[section.title] ?? "•"}</span>
                      {section.title}
                    </h4>
                    <ul>
                      {section.items.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </section>
                ))}
              </article>
            );
          })}
        </div>

        <footer className="whats-new-modal__footer">
          {isHistory ? (
            <ActionButton variant="primary" onClick={onClose} autoFocus>
              Schließen
            </ActionButton>
          ) : (
            <>
              <p>
                {onShowFullChangelog ? (
                  <button
                    type="button"
                    className="whats-new-modal__link"
                    onClick={onShowFullChangelog}
                  >
                    Gesamtes Änderungsprotokoll anzeigen
                  </button>
                ) : (
                  "Diese Hinweise kannst du später über die Versionsnummer erneut öffnen."
                )}
              </p>
              <ActionButton variant="primary" onClick={onClose} autoFocus>
                Weiter zu Face Manager
              </ActionButton>
            </>
          )}
        </footer>
      </section>
    </div>
  );
};

export default WhatsNewModal;
