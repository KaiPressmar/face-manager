import LoadingStatus from "../shared/LoadingStatus";
import { useContext, useEffect, useId, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import { imageThumbnailUrl } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import { subscribeToTopic } from "../../utils/events";
import FavoriteToggle from "../shared/FavoriteToggle";
import { VisualSearchNavigationContext } from "./VisualSearchNavigation";
import SemanticSearchControls from "./SemanticSearchControls";
import {
  searchPhotoContent,
  warmSemanticSearch,
  type SemanticSearchResult,
  type SemanticSearchScope,
} from "./semanticSearchApi";
import { useSemanticSearchStatus } from "./useSemanticSearchStatus";
import { MAX_SEARCH_MATCHES, photoIndexBlockedReasonLabel } from "./visualSearchApi";
import { focusRevealedMatch, revealedCountLabel, useRevealedMatches } from "./useRevealedMatches";
import "./visual-search.css";

export default function SemanticSearchDialog({
  scope,
  onClose,
}: {
  scope?: SemanticSearchScope;
  onClose: () => void;
}) {
  const navigation = useContext(VisualSearchNavigationContext);
  const control = useSemanticSearchStatus();
  const dialog = useRef<HTMLElement>(null);
  const searchField = useRef<HTMLInputElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const matchesHeading = useRef<HTMLHeadingElement>(null);
  const appliedSearchFocus = useRef(false);
  const request = useRef<AbortController>();
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const title = useId();
  const [text, setText] = useState("");
  const [scoped, setScoped] = useState(Boolean(scope));
  const [result, setResult] = useState<SemanticSearchResult>();
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState("");
  const favoritesOnly = Boolean(scope?.favorites_only || scope?.favoritesOnly);
  const openOptions = scoped && favoritesOnly ? { favoritesOnly: true as const } : undefined;
  const scopeLabel = (() => {
    const base =
      scope?.album_id && (scope.from_date || scope.to_date)
        ? "Aktuelles Album und Zeitraum"
        : scope?.album_id
          ? "Aktuelles Album"
          : scope?.from_date || scope?.to_date
            ? "Aktueller Zeitraum"
            : "";
    return favoritesOnly ? (base ? `${base} (nur Favoriten)` : "Nur Favoriten") : base;
  })();
  const canSearch = Boolean(control.status?.enabled && control.status.indexed > 0);
  const preparationHint = photoIndexBlockedReasonLabel(control.status?.blocked_reason);
  const partialResult =
    result &&
    (result.coverage?.indexed !== undefined
      ? result.coverage.indexed < result.coverage.total
      : result.status.indexed < result.status.total);
  const { visible, hasMore, showMore, firstNewId } = useRevealedMatches(result?.items, result);
  useModalFocus(dialog, onClose);
  // Load the search model and photo vectors while the user types, so the first search is quick.
  useEffect(() => {
    void warmSemanticSearch();
  }, []);
  useEffect(() => {
    if (firstNewId !== undefined)
      focusRevealedMatch(dialog.current, firstNewId, matchesHeading.current);
  }, [firstNewId]);
  useEffect(() => {
    if (!canSearch || appliedSearchFocus.current) return;
    appliedSearchFocus.current = true;
    if (document.activeElement === closeButton.current) searchField.current?.focus();
  }, [canSearch]);
  useEffect(() => {
    const unsubscribe = subscribeToTopic<{ reason?: string }>("clusters", (event) => {
      if (event.reason === "database_import") closeRef.current();
    });
    return () => {
      request.current?.abort();
      unsubscribe();
    };
  }, []);

  const run = async () => {
    if (!text.trim() || !canSearch || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setSearching(true);
    setResult(undefined);
    setError("");
    try {
      const next = await searchPhotoContent(
        text.trim(),
        scoped ? (scope ?? {}) : {},
        controller.signal,
      );
      if (!controller.signal.aborted) setResult(next);
    } catch (failure) {
      if (!controller.signal.aborted)
        setError(failure instanceof Error ? failure.message : "Die Suche ist fehlgeschlagen.");
    } finally {
      if (request.current === controller) {
        request.current = undefined;
        if (!controller.signal.aborted) setSearching(false);
      }
    }
  };

  return (
    <div className="visual-search-overlay">
      <section
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title}
        className="visual-search-dialog"
      >
        <header className="visual-search-dialog__header">
          <h2 id={title}>Fotos nach Inhalt suchen</h2>
          <button
            ref={closeButton}
            type="button"
            className="secondary-button"
            data-initial-focus={!canSearch || undefined}
            onClick={onClose}
          >
            Schließen
          </button>
        </header>
        {!control.status?.enabled && <SemanticSearchControls state={control} onLeave={onClose} />}
        {control.status?.enabled && (
          <form
            className="semantic-search-form"
            onSubmit={(event) => {
              event.preventDefault();
              void run();
            }}
          >
            <label>
              Fotoinhalt beschreiben{" "}
              <input
                ref={searchField}
                type="search"
                maxLength={240}
                value={text}
                placeholder="Hund am Strand"
                data-initial-focus={canSearch || undefined}
                disabled={searching}
                onChange={(event) => {
                  setText(event.currentTarget.value);
                  setResult(undefined);
                  setError("");
                }}
              />
            </label>
            {scope && (
              <label>
                Suchbereich{" "}
                <select
                  value={scoped ? "current" : "all"}
                  disabled={searching}
                  onChange={(event) => {
                    setScoped(event.currentTarget.value === "current");
                    setResult(undefined);
                    setError("");
                  }}
                >
                  <option value="current">{scopeLabel || "Aktueller Zeitraum"}</option>
                  <option value="all">Ganze Bibliothek</option>
                </select>
              </label>
            )}
            <button
              type="submit"
              className="primary-button"
              disabled={!canSearch || searching || !text.trim()}
            >
              Nach Inhalt suchen
            </button>
            {!canSearch && (
              <p role="status">
                {preparationHint ??
                  "Sobald erste Fotos vorbereitet sind, kannst du sie durchsuchen."}
              </p>
            )}
          </form>
        )}
        {searching && <LoadingStatus>Fotos werden gesucht …</LoadingStatus>}
        {error && <p role="alert">{error}</p>}
        {canSearch && result && (
          <section className="visual-search-dialog__matches">
            <h3 ref={matchesHeading} tabIndex={-1}>
              Treffer
            </h3>
            <p role="status">
              {hasMore
                ? revealedCountLabel(visible.length, result.items.length)
                : result.items.length
                  ? countWithLabel(result.items.length, "Treffer", "Treffer")
                  : "Keine Treffer im gewählten Bereich."}
            </p>
            {(partialResult || (result.truncated && !hasMore)) && (
              <p>
                {partialResult && "Durchsucht wurden die bereits vorbereiteten Fotos."}
                {partialResult && result.truncated && !hasMore && " "}
                {result.truncated &&
                  !hasMore &&
                  `Angezeigt werden die ${MAX_SEARCH_MATCHES} passendsten Fotos. Mit einem genaueren Suchbegriff oder einem kleineren Zeitraum findest du gezielter.`}
              </p>
            )}
            <ol className="visual-search-dialog__matches-grid">
              {visible.map((item) => (
                <li key={item.id} className="visual-search-dialog__match-item">
                  <button
                    type="button"
                    className="visual-search-dialog__match"
                    data-match-id={item.id}
                    disabled={!navigation}
                    onClick={() => {
                      onClose();
                      navigation?.([item.id], "semantic", openOptions);
                    }}
                  >
                    <img src={imageThumbnailUrl(item)} alt="" loading="lazy" decoding="async" />
                    <span>{item.filename || `Foto ${item.id}`}</span>
                  </button>
                  <span className="visual-search-dialog__match-favorite">
                    <FavoriteToggle
                      imageId={item.id}
                      loaded={item.is_favorite}
                      filename={item.filename || `Foto ${item.id}`}
                      variant="badge"
                    />
                  </span>
                </li>
              ))}
            </ol>
            {hasMore && (
              <button type="button" className="secondary-button" onClick={() => showMore()}>
                Weitere Treffer anzeigen
              </button>
            )}
            {navigation && result.items.length > 0 && (
              <button
                type="button"
                className="secondary-button"
                onClick={() => {
                  onClose();
                  navigation(
                    result.items.map((item) => item.id),
                    "semantic",
                    openOptions,
                  );
                }}
              >
                {result.items.length === 1
                  ? "1 Treffer in Bilder öffnen"
                  : `Alle ${countWithLabel(result.items.length, "Treffer", "Treffer")} in Bilder öffnen`}
              </button>
            )}
          </section>
        )}
        {control.status?.enabled && (
          <details className="visual-search-dialog__settings">
            <summary>Inhaltssuche verwalten</summary>
            <SemanticSearchControls state={control} onLeave={onClose} />
          </details>
        )}
      </section>
    </div>
  );
}
