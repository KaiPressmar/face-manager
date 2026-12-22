import LoadingStatus from "../shared/LoadingStatus";
import { useContext, useEffect, useId, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import { imageThumbnailUrl } from "../../utils/api";
import { subscribeToTopic } from "../../utils/events";
import { countWithLabel } from "../../utils/germanFormatting";
import FavoriteToggle from "../shared/FavoriteToggle";
import {
  VisualSearchNavigationContext,
  type VisualSearchOpenOptions,
} from "./VisualSearchNavigation";
import {
  clearVisualSearchIndex,
  MAX_SEARCH_MATCHES,
  MAX_VISUAL_EXAMPLE_BYTES,
  searchSimilarPhotos,
  updateVisualSearchSettings,
  VisualReferencePendingError,
  visualSearchStatusLabel,
  type VisualSearchMatch,
  type VisualSearchResult,
} from "./visualSearchApi";
import { useVisualIndexStatus } from "./VisualIndexStatus";
import { VisualModelSetup } from "../setup/ModelPackageControls";
import { useModelPackage } from "../setup/useModelPackage";
import { focusRevealedMatch, revealedCountLabel, useRevealedMatches } from "./useRevealedMatches";
import "./visual-search.css";

type LibraryPhoto = { id: number; filename: string; thumbnail_version?: string | null };
export type VisualSearchScope = { label: string; favoritesOnly?: true } & (
  { albumId: string } | { personId: number } | { favoritesOnly: true }
);
type Reference = { photo: LibraryPhoto } | { file: File };
type SettingsAction = "enable" | "disable" | "pause" | "resume" | "clear";
const MIN_VISIBLE_SIMILARITY = 0.55;

interface VisualSearchDialogProps {
  initialPhoto?: LibraryPhoto;
  scope?: VisualSearchScope;
  onClose: () => void;
  onOpenPhotos?: (imageIds: number[], options?: VisualSearchOpenOptions) => void;
}

function Thumbnail({ url }: { url: string }) {
  const [unavailable, setUnavailable] = useState(false);
  return unavailable ? (
    <span className="visual-search-thumbnail__fallback">Keine Vorschau</span>
  ) : (
    <img alt="" src={url} loading="lazy" decoding="async" onError={() => setUnavailable(true)} />
  );
}

const reportError = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

export default function VisualSearchDialog({
  initialPhoto,
  scope,
  onClose,
  onOpenPhotos,
}: VisualSearchDialogProps) {
  const navigateToPhotos = useContext(VisualSearchNavigationContext);
  const dialog = useRef<HTMLElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const comparisonHeading = useRef<HTMLHeadingElement>(null);
  const comparisonOpener = useRef<HTMLButtonElement>();
  const matchesHeading = useRef<HTMLHeadingElement>(null);
  const settingsRequest = useRef<AbortController>();
  const headingId = useId();
  const scopeId = useId();
  const [reference, setReference] = useState<Reference | undefined>(
    initialPhoto ? { photo: initialPhoto } : undefined,
  );
  const [preview, setPreview] = useState<{ file: File; url: string }>();
  const [useScope, setUseScope] = useState(false);
  const {
    status,
    error: statusError,
    busy: indexChangePending,
    change: changeIndex,
    refresh: refreshStatus,
  } = useVisualIndexStatus();
  const model = useModelPackage("visual");
  const [settingsError, setSettingsError] = useState("");
  const [settingsAction, setSettingsAction] = useState<SettingsAction>();
  const [confirmClear, setConfirmClear] = useState(false);
  const [searchRevision, setSearchRevision] = useState(0);
  const [searchError, setSearchError] = useState("");
  const [result, setResult] = useState<VisualSearchResult>();
  const [comparedPhotoId, setComparedPhotoId] = useState<number>();
  const [showOtherResults, setShowOtherResults] = useState(false);
  const [fileError, setFileError] = useState("");
  const [searchStage, setSearchStage] = useState<"searching" | "priority" | "idle">("idle");
  useModalFocus(dialog, onClose);

  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const unsubscribe = subscribeToTopic<{ reason?: string }>("clusters", (event) => {
      if (event?.reason === "database_import") closeRef.current();
    });
    return () => {
      unsubscribe();
      settingsRequest.current?.abort();
      settingsRequest.current = undefined;
    };
  }, []);

  const example = reference && "file" in reference ? reference.file : undefined;
  useEffect(() => {
    if (!example) return;
    const url = URL.createObjectURL(example);
    setPreview({ file: example, url });
    return () => URL.revokeObjectURL(url);
  }, [example]);

  const changeSettings = async (action: SettingsAction) => {
    if (settingsRequest.current || indexChangePending) return;
    const request = new AbortController();
    settingsRequest.current = request;
    setSettingsAction(action);
    setSettingsError("");
    try {
      const updated = await changeIndex(() =>
        action === "clear"
          ? clearVisualSearchIndex(request.signal)
          : updateVisualSearchSettings(
              action === "enable" || action === "disable"
                ? { enabled: action === "enable" }
                : { paused: action === "pause" },
              request.signal,
            ),
      );
      if (!updated || request.signal.aborted) return;
      setConfirmClear(false);
      if (action === "disable" || action === "clear") clearResults();
    } catch (error) {
      if (!request.signal.aborted)
        setSettingsError(reportError(error, "Die Einstellung konnte nicht gespeichert werden."));
    } finally {
      if (settingsRequest.current === request) {
        settingsRequest.current = undefined;
        setSettingsAction(undefined);
      }
    }
  };

  const clearResults = () => {
    setResult(undefined);
    setComparedPhotoId(undefined);
    setShowOtherResults(false);
    setSearchError("");
    comparisonOpener.current = undefined;
  };
  const changeReference = (next: Reference) => {
    clearResults();
    setReference(next);
  };
  const retrySearch = () => {
    clearResults();
    setSearchRevision((value) => value + 1);
  };
  const chooseExample = (file?: File) => {
    if (!file) return;
    if (!file.size || file.size > MAX_VISUAL_EXAMPLE_BYTES) {
      setFileError(
        file.size
          ? "Das Beispielbild darf höchstens 16 MB groß sein."
          : "Die gewählte Datei ist leer.",
      );
      return;
    }
    setFileError("");
    changeReference({ file });
  };

  const canSearch = Boolean(status?.enabled && status.indexed > 0);
  // A registered reference can be queued before the first normal index entry.
  // An older backend has no phase information and keeps its existing behavior.
  const canQueueReference = Boolean(
    reference &&
    "photo" in reference &&
    status?.enabled &&
    !status.paused &&
    typeof status.phase === "string" &&
    status.state !== "unavailable",
  );
  const canQuery = canSearch || canQueueReference;
  const albumId = useScope && scope && "albumId" in scope ? scope.albumId : undefined;
  const personId = useScope && scope && "personId" in scope ? scope.personId : undefined;
  const favoritesOnly = useScope && scope?.favoritesOnly === true ? (true as const) : undefined;
  const openPhotos =
    onOpenPhotos || navigateToPhotos
      ? (imageIds: number[]) => {
          const options = favoritesOnly ? { favoritesOnly } : undefined;
          if (onOpenPhotos) onOpenPhotos(imageIds, options);
          else navigateToPhotos?.(imageIds, undefined, options);
        }
      : undefined;
  useEffect(() => {
    if (!reference || !canQuery) {
      setSearchStage("idle");
      return;
    }
    const request = new AbortController();
    const source =
      "photo" in reference ? { imageId: reference.photo.id } : { file: reference.file };
    const selectedScope =
      albumId || personId !== undefined || favoritesOnly
        ? { albumId, personId, favoritesOnly }
        : undefined;
    let retryTimer: number | undefined;
    setSearchError("");
    async function run(allowRetry: boolean) {
      setSearchStage("searching");
      try {
        const next = await searchSimilarPhotos(source, selectedScope, request.signal);
        if (!request.signal.aborted) setResult(next);
      } catch (error) {
        if (request.signal.aborted) return;
        if (allowRetry && "imageId" in source && error instanceof VisualReferencePendingError) {
          setSearchStage("priority");
          retryTimer = window.setTimeout(() => {
            retryTimer = undefined;
            void run(false);
          }, 1800);
          return;
        }
        setSearchError(reportError(error, "Ähnliche Fotos konnten nicht gesucht werden."));
      } finally {
        if (!request.signal.aborted && retryTimer === undefined) setSearchStage("idle");
      }
    }
    void run(true);
    return () => {
      request.abort();
      window.clearTimeout(retryTimer);
    };
  }, [albumId, canQuery, favoritesOnly, personId, reference, searchRevision]);

  const sourcePhoto = reference && "photo" in reference ? reference.photo : undefined;
  const sourceName = example?.name || sourcePhoto?.filename || "Ausgangsfoto";
  const sourceUrl = sourcePhoto
    ? imageThumbnailUrl(sourcePhoto)
    : preview?.file === example
      ? preview?.url
      : undefined;
  const allItems = canQuery ? result?.items : undefined;
  const isStrongMatch = (item: VisualSearchMatch) =>
    item.is_variant || item.score >= MIN_VISIBLE_SIMILARITY;
  const strongItems = allItems?.filter(isStrongMatch);
  // Weaker matches follow the strong ones, so revealing them never reshuffles what is already shown.
  const items =
    showOtherResults && allItems && strongItems
      ? [...strongItems, ...allItems.filter((item) => !isStrongMatch(item))]
      : strongItems;
  const hasOtherResults = Boolean(
    !showOtherResults && allItems && strongItems && allItems.length > strongItems.length,
  );
  const comparison = items?.find((item) => item.id === comparedPhotoId) ?? items?.[0];
  const partialResult = result && result.status.indexed < result.status.total;
  // The reveal state follows the server result, never the re-filtered list above.
  const { visible, hasMore, showMore, firstNewId } = useRevealedMatches(items, result);
  const lastMatch = allItems?.[allItems.length - 1];
  const showCapHint = Boolean(
    result?.truncated &&
    items &&
    !hasMore &&
    lastMatch &&
    (showOtherResults || isStrongMatch(lastMatch)),
  );
  useEffect(() => {
    if (firstNewId !== undefined)
      focusRevealedMatch(dialog.current, firstNewId, matchesHeading.current);
  }, [firstNewId]);
  const photoName = (item: VisualSearchMatch) => item.filename || `Foto ${item.id}`;

  return (
    <div className="visual-search-overlay">
      <section
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
        className="visual-search-dialog"
      >
        <header className="visual-search-dialog__header">
          <div>
            <h2 id={headingId}>Ähnliche Fotos suchen</h2>
            <p>Vergleiche Bildmotive mit Fotos aus deiner Bibliothek.</p>
          </div>
          <button type="button" className="secondary-button" data-initial-focus onClick={onClose}>
            Schließen
          </button>
        </header>

        {!status && !statusError && (
          <LoadingStatus>Die visuelle Suche wird geladen …</LoadingStatus>
        )}
        {statusError && (
          <p className="visual-search-dialog__error" role="alert">
            {statusError}{" "}
            <button type="button" className="secondary-button" onClick={refreshStatus}>
              Status erneut laden
            </button>
          </p>
        )}
        {settingsError && (
          <p className="visual-search-dialog__error" role="alert">
            {settingsError}
          </p>
        )}
        {status && !model.installed && (
          <section className="visual-search-dialog__setup">
            <h3>Modell für ähnliche Fotos einrichten</h3>
            <VisualModelSetup
              model={model}
              showInstalled={false}
              onInstalled={refreshStatus}
              onLeave={onClose}
            />
          </section>
        )}
        {status && !status.enabled && (
          <section className="visual-search-dialog__setup">
            <h3>Visuelle Suche aktivieren</h3>
            <button
              type="button"
              className="neon-button"
              disabled={!model.installed || indexChangePending || Boolean(settingsAction)}
              onClick={() => void changeSettings("enable")}
            >
              {settingsAction === "enable" ? "Wird aktiviert …" : "Visuelle Suche aktivieren"}
            </button>
          </section>
        )}

        {status?.enabled && (
          <>
            <section className="visual-search-dialog__status" aria-label="Vorbereitung der Fotos">
              <div>
                <p role="status">{visualSearchStatusLabel(status)}</p>
                {status.total > 0 ? (
                  <>
                    <p>
                      {status.indexed.toLocaleString("de-DE")} von{" "}
                      {countWithLabel(status.total, "Foto", "Fotos")} vorbereitet.
                    </p>
                    <progress
                      max={status.total}
                      value={status.indexed}
                      aria-label="Vorbereitete Fotos"
                    />
                  </>
                ) : (
                  status.state === "ready" && (
                    <p>Für die visuelle Suche sind noch keine Fotos verfügbar.</p>
                  )
                )}
              </div>
              <button
                type="button"
                className="secondary-button"
                disabled={indexChangePending || Boolean(settingsAction)}
                onClick={() => void changeSettings(status.paused ? "resume" : "pause")}
              >
                {status.paused ? "Vorbereitung fortsetzen" : "Vorbereitung pausieren"}
              </button>
              {status.state === "unavailable" && (
                <button type="button" className="secondary-button" onClick={refreshStatus}>
                  Status prüfen
                </button>
              )}
            </section>

            <div className="visual-search-dialog__tools">
              <button
                type="button"
                className={reference ? "secondary-button" : "primary-button"}
                onClick={() => fileInput.current?.click()}
              >
                {example ? "Anderes Beispielbild wählen" : "Beispielbild wählen"}
              </button>
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
                ref={fileInput}
                hidden
                aria-label="Beispielbild"
                onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  event.currentTarget.value = "";
                  chooseExample(file);
                }}
              />
              {initialPhoto && example && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    setFileError("");
                    changeReference({ photo: initialPhoto });
                  }}
                >
                  Ausgangsfoto verwenden
                </button>
              )}
              {scope ? (
                <div className="visual-search-dialog__scope">
                  <label htmlFor={scopeId}>Suchbereich</label>
                  <select
                    id={scopeId}
                    value={useScope ? "scope" : "library"}
                    onChange={(event) => {
                      clearResults();
                      setUseScope(event.target.value === "scope");
                    }}
                  >
                    <option value="library">Ganze Bibliothek</option>
                    <option value="scope">{scope.label}</option>
                  </select>
                </div>
              ) : (
                <p>Suchbereich: ganze Bibliothek</p>
              )}
            </div>
            {fileError && (
              <p className="visual-search-dialog__error" role="alert">
                {fileError}
              </p>
            )}
            {!reference && <p>Wähle ein JPEG-, PNG- oder WebP-Bild von diesem Gerät.</p>}
            {reference &&
              !canQuery &&
              (status.state === "pending" || status.state === "indexing") && (
                <p>Die Suche startet, sobald erste Fotos vorbereitet sind.</p>
              )}
            {reference && !canQuery && status.paused && (
              <p>Setze die Vorbereitung fort, um nach diesem Bild zu suchen.</p>
            )}
            {searchStage === "searching" && (
              <LoadingStatus>Ähnliche Fotos werden gesucht …</LoadingStatus>
            )}
            {searchStage === "priority" && (
              <p role="status">
                Das Ausgangsfoto wird mit Vorrang vorbereitet. Die Suche wird dann einmal
                wiederholt.
              </p>
            )}
            {searchError && canQuery && (
              <p className="visual-search-dialog__error" role="alert">
                {searchError}{" "}
                <button type="button" className="secondary-button" onClick={retrySearch}>
                  Suche wiederholen
                </button>
              </p>
            )}

            {reference && (
              <section
                className="visual-search-dialog__comparison"
                aria-labelledby={`${headingId}-comparison`}
              >
                <h3 ref={comparisonHeading} id={`${headingId}-comparison`} tabIndex={-1}>
                  {comparison ? "Bildvergleich" : "Suchbild"}
                </h3>
                <div className="visual-search-dialog__pair">
                  <figure>
                    {sourceUrl && <Thumbnail key={sourceUrl} url={sourceUrl} />}
                    <figcaption>{sourceName}</figcaption>
                  </figure>
                  {comparison && (
                    <figure>
                      <Thumbnail key={comparison.id} url={imageThumbnailUrl(comparison)} />
                      <figcaption>{photoName(comparison)}</figcaption>
                    </figure>
                  )}
                </div>
                {comparedPhotoId !== undefined && (
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => comparisonOpener.current?.focus()}
                  >
                    Zur Trefferliste
                  </button>
                )}
              </section>
            )}

            {items && (
              <section
                aria-labelledby={`${headingId}-matches`}
                className="visual-search-dialog__matches"
              >
                <h3 ref={matchesHeading} id={`${headingId}-matches`} tabIndex={-1}>
                  Ähnliche Fotos
                </h3>
                <p role="status">
                  {hasMore
                    ? revealedCountLabel(visible.length, items.length)
                    : items.length
                      ? countWithLabel(items.length, "Treffer", "Treffer")
                      : "Keine deutliche Bildähnlichkeit gefunden."}
                </p>
                {(partialResult || showCapHint) && (
                  <p>
                    {partialResult && "Durchsucht wurden die bereits vorbereiteten Fotos."}
                    {partialResult && showCapHint && " "}
                    {showCapHint && `Angezeigt werden die ${MAX_SEARCH_MATCHES} ähnlichsten Fotos.`}
                  </p>
                )}
                {!!items.length && (
                  <ol className="visual-search-dialog__matches-grid">
                    {visible.map((item) => (
                      <li key={item.id} className="visual-search-dialog__match-item">
                        <button
                          type="button"
                          aria-pressed={comparison?.id === item.id}
                          className="visual-search-dialog__match"
                          data-match-id={item.id}
                          onClick={(event) => {
                            comparisonOpener.current = event.currentTarget;
                            setComparedPhotoId(item.id);
                            comparisonHeading.current?.focus();
                          }}
                        >
                          <Thumbnail url={imageThumbnailUrl(item)} />
                          <span>{photoName(item)}</span>
                          <span className="visual-search-dialog__match-action">Vergleichen</span>
                        </button>
                        <span className="visual-search-dialog__match-favorite">
                          <FavoriteToggle
                            imageId={item.id}
                            loaded={item.is_favorite}
                            filename={photoName(item)}
                            variant="badge"
                          />
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
                {hasMore && (
                  <button type="button" className="secondary-button" onClick={() => showMore()}>
                    Weitere Treffer anzeigen
                  </button>
                )}
                <div className="visual-search-dialog__tools">
                  {openPhotos && items.length > 0 && (
                    <button
                      type="button"
                      className="neon-button"
                      onClick={() => {
                        onClose();
                        openPhotos(items.map((item) => item.id));
                      }}
                    >
                      {items.length === 1
                        ? "1 Treffer in Bilder öffnen"
                        : `Alle ${countWithLabel(items.length, "Treffer", "Treffer")} in Bilder öffnen`}
                    </button>
                  )}
                  {result && status.indexed > result.status.indexed && (
                    <button type="button" className="secondary-button" onClick={retrySearch}>
                      Neue Treffer suchen
                    </button>
                  )}
                  {hasOtherResults && !hasMore && (
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => {
                        // Keep the revealed count; the weaker matches continue the same list.
                        setShowOtherResults(true);
                        showMore(allItems?.length);
                      }}
                    >
                      Auch schwächere Ergebnisse zeigen
                    </button>
                  )}
                </div>
              </section>
            )}

            <details className="visual-search-dialog__settings">
              <summary>Visuelle Suche verwalten</summary>
              <div className="visual-search-dialog__tools">
                <button
                  type="button"
                  className="secondary-button"
                  disabled={indexChangePending || Boolean(settingsAction)}
                  onClick={() => void changeSettings("disable")}
                >
                  Visuelle Suche deaktivieren
                </button>
                {!confirmClear && (
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={indexChangePending || Boolean(settingsAction) || status.indexed === 0}
                    onClick={() => setConfirmClear(true)}
                  >
                    Suchindex löschen
                  </button>
                )}
              </div>
              {confirmClear && (
                <div>
                  <p>
                    Die vorhandenen Suchdaten werden gelöscht. Du kannst die Vorbereitung
                    anschließend neu starten.
                  </p>
                  <div className="visual-search-dialog__tools">
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={indexChangePending || Boolean(settingsAction)}
                      onClick={() => setConfirmClear(false)}
                    >
                      Abbrechen
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={indexChangePending || Boolean(settingsAction)}
                      onClick={() => void changeSettings("clear")}
                    >
                      Suchindex jetzt löschen
                    </button>
                  </div>
                </div>
              )}
            </details>
          </>
        )}
      </section>
    </div>
  );
}
