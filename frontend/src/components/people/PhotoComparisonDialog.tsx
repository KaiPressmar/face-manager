import { useId, useLayoutEffect, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import { imageDisplayUrl, imageThumbnailUrl } from "../../utils/api";
import FavoriteToggle from "../shared/FavoriteToggle";
import LoadingStatus from "../shared/LoadingStatus";
import "./PhotoComparisonDialog.css";

const zoomLevels = [1, 1.5, 2, 3, 4];

function scrollFraction(view: HTMLElement) {
  return {
    x:
      view.scrollWidth > view.clientWidth
        ? view.scrollLeft / (view.scrollWidth - view.clientWidth)
        : 0.5,
    y:
      view.scrollHeight > view.clientHeight
        ? view.scrollTop / (view.scrollHeight - view.clientHeight)
        : 0.5,
  };
}

function moveTo(view: HTMLElement, position: ReturnType<typeof scrollFraction>) {
  view.scrollLeft = position.x * (view.scrollWidth - view.clientWidth);
  view.scrollTop = position.y * (view.scrollHeight - view.clientHeight);
}

export interface ComparisonPhoto {
  id: number;
  filename?: string | null;
  thumbnail_version?: string | null;
  /** Loaded favorite state; only used when the dialog offers favorites. */
  is_favorite?: boolean;
}

interface PhotoPaneProps {
  id: string;
  hintId: string;
  label: string;
  photo: ComparisonPhoto;
  index: number;
  zoom: number;
  onZoom: (zoom: number) => void;
  onScroll: () => void;
  viewRef: (view: HTMLDivElement | null) => void;
  favorites: boolean;
  visibleInCompact: boolean;
  separateZoom: boolean;
}

type PhotoSource = "original" | "preview";
type PhotoMedia =
  | { kind: "loading"; source: PhotoSource }
  | { kind: "ready"; source: PhotoSource; width: number; height: number }
  | { kind: "unavailable" };

function ComparisonZoom({
  label,
  zoom,
  onZoom,
}: {
  label: string;
  zoom: number;
  onZoom: (zoom: number) => void;
}) {
  return (
    <div className="photo-comparison__zoom" role="group" aria-label={label}>
      {zoomLevels.map((level) => (
        <button
          key={level}
          type="button"
          aria-pressed={zoom === level}
          onClick={() => onZoom(level)}
        >
          {level === 1 ? "Einpassen" : `${level * 100} %`}
        </button>
      ))}
    </div>
  );
}

function PhotoPane({
  id,
  hintId,
  label,
  photo,
  index,
  zoom,
  onZoom,
  onScroll,
  viewRef,
  favorites,
  visibleInCompact,
  separateZoom,
}: PhotoPaneProps) {
  const view = useRef<HTMLDivElement | null>(null);
  const retryButton = useRef<HTMLButtonElement>(null);
  const position = useRef({ x: 0.5, y: 0.5 });
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [media, setMedia] = useState<PhotoMedia>({ kind: "loading", source: "original" });
  const [retry, setRetry] = useState<number>();
  const name = photo.filename || `Foto ${index + 1}`;
  const fit =
    media.kind === "ready"
      ? Math.min(viewport.width / media.width, viewport.height / media.height)
      : 0;
  const previewReady = media.kind === "ready" && media.source === "preview";
  const canRetry = previewReady || media.kind === "unavailable";

  useLayoutEffect(() => {
    const scroller = view.current!;
    const measure = () =>
      setViewport({ width: scroller.clientWidth, height: scroller.clientHeight });
    const observer = new ResizeObserver(measure);
    observer.observe(scroller);
    measure();
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    if (view.current && fit > 0) moveTo(view.current, position.current);
  }, [fit, zoom]);

  return (
    <section
      id={id}
      className="photo-comparison__pane"
      aria-label={name}
      data-compact-inactive={!visibleInCompact || undefined}
    >
      <header>
        <div className="photo-comparison__pane-title">
          <span>{label}</span>
          <h3 title={name}>{name}</h3>
        </div>
        {favorites && (
          <FavoriteToggle
            imageId={photo.id}
            loaded={photo.is_favorite}
            filename={name}
            variant="inline"
            showLabel
          />
        )}
        {separateZoom && <ComparisonZoom label={`Zoom für ${name}`} zoom={zoom} onZoom={onZoom} />}
      </header>
      <div
        className="photo-comparison__viewport"
        ref={(element) => {
          view.current = element;
          viewRef(element);
        }}
        tabIndex={0}
        aria-label={`Bildausschnitt für ${name}`}
        aria-describedby={hintId}
        onScroll={() => {
          if (!view.current || media.kind !== "ready") return;
          position.current = scrollFraction(view.current);
          onScroll();
        }}
      >
        {media.kind !== "unavailable" && (
          <img
            key={`${media.source}/${retry}`}
            alt={name}
            src={
              media.source === "preview"
                ? imageThumbnailUrl(photo, retry)
                : imageDisplayUrl(photo.id, retry)
            }
            style={
              media.kind === "ready"
                ? { width: media.width * fit * zoom, height: media.height * fit * zoom }
                : { visibility: "hidden" }
            }
            onLoad={(event) => {
              if (media.source === "original" && document.activeElement === retryButton.current) {
                view.current?.focus({ preventScroll: true });
              }
              const { naturalWidth, naturalHeight } = event.currentTarget;
              setMedia({
                kind: "ready",
                source: media.source,
                width: naturalWidth,
                height: naturalHeight,
              });
            }}
            onError={() =>
              setMedia(
                media.source === "preview"
                  ? { kind: "unavailable" }
                  : { kind: "loading", source: "preview" },
              )
            }
          />
        )}
        {media.kind !== "ready" && (
          <div className="photo-comparison__status">
            {media.kind === "unavailable" ? (
              <p role="status">Original und Vorschau sind nicht verfügbar.</p>
            ) : (
              <LoadingStatus>
                {media.source === "original"
                  ? "Original wird geladen …"
                  : "Original nicht verfügbar. Vorschau wird geladen …"}
              </LoadingStatus>
            )}
          </div>
        )}
      </div>
      {(canRetry || (retry !== undefined && media.kind === "loading")) && (
        <footer>
          {previewReady && <span role="status">Original nicht verfügbar · Vorschau</span>}
          <button
            ref={retryButton}
            type="button"
            className="secondary-button"
            aria-disabled={!canRetry}
            onClick={() => {
              if (!canRetry) return;
              setRetry(Date.now());
              setMedia({ kind: "loading", source: "original" });
            }}
          >
            Original erneut laden
          </button>
        </footer>
      )}
    </section>
  );
}

export default function PhotoComparisonDialog({
  photos,
  onClose,
  favorites = false,
  neutral = false,
}: {
  photos: readonly [ComparisonPhoto, ComparisonPhoto];
  onClose: () => void;
  /** Show the heart per photo; only for full photo data from the library. */
  favorites?: boolean;
  /** Evidence groups are peers; neither is an established reference. */
  neutral?: boolean;
}) {
  const dialog = useRef<HTMLDivElement>(null);
  const instanceId = useId();
  const hintId = `${instanceId}-hint`;
  const viewports = useRef<Array<HTMLDivElement | null>>([]);
  const mirroredScroll = useRef<Array<{ left: number; top: number } | undefined>>([]);
  const [zoom, setZoom] = useState<[number, number]>([1, 1]);
  const [sync, setSync] = useState(false);
  const [compactPane, setCompactPane] = useState(0);
  const comparisonLabels = [neutral ? "A · Foto" : "A · Referenz", "B · Vergleich"] as const;
  useModalFocus(dialog, onClose);

  const syncScroll = (index: number) => {
    const from = viewports.current[index];
    const to = viewports.current[1 - index];
    if (!sync || !from || !to) return;
    const mirrored = mirroredScroll.current[index];
    mirroredScroll.current[index] = undefined;
    if (mirrored?.left === from.scrollLeft && mirrored.top === from.scrollTop) return;
    const position = scrollFraction(from);
    const previous = scrollFraction(to);
    const left = to.scrollLeft;
    const top = to.scrollTop;
    moveTo(to, {
      x: from.scrollWidth > from.clientWidth ? position.x : previous.x,
      y: from.scrollHeight > from.clientHeight ? position.y : previous.y,
    });
    if (left !== to.scrollLeft || top !== to.scrollTop) {
      mirroredScroll.current[1 - index] = { left: to.scrollLeft, top: to.scrollTop };
    }
  };

  return (
    <div className="photo-comparison-backdrop">
      <div
        ref={dialog}
        className="photo-comparison"
        role="dialog"
        aria-modal="true"
        aria-label="Fotos vergleichen"
      >
        <header className="photo-comparison__header">
          <div className="photo-comparison__title">
            <h2>Fotos vergleichen</h2>
            <small id={hintId} className="photo-comparison__hint">
              Pfeiltasten verschieben den Ausschnitt
            </small>
          </div>
          <button type="button" className="secondary-button" onClick={onClose} data-initial-focus>
            Schließen
          </button>
          <div className="photo-comparison__controls">
            <div className="photo-comparison__switch" role="group" aria-label="Foto wählen">
              {comparisonLabels.map((label, index) => (
                <button
                  key={label}
                  type="button"
                  className="secondary-button"
                  aria-controls={`${instanceId}-photo-${index}`}
                  aria-pressed={compactPane === index}
                  onClick={() => setCompactPane(index)}
                >
                  {label}
                </button>
              ))}
            </div>
            <label>
              <input
                type="checkbox"
                checked={sync}
                onChange={(event) => {
                  setSync(event.target.checked);
                  mirroredScroll.current = [];
                  if (event.target.checked) {
                    setZoom([zoom[compactPane], zoom[compactPane]]);
                    const source = viewports.current[compactPane];
                    const target = viewports.current[1 - compactPane];
                    if (source && target) moveTo(target, scrollFraction(source));
                  }
                }}
              />
              Zoom und Ausschnitt koppeln
            </label>
            {sync && (
              <ComparisonZoom
                label="Zoom für beide Fotos"
                zoom={zoom[0]}
                onZoom={(value) => setZoom([value, value])}
              />
            )}
          </div>
        </header>
        <div className="photo-comparison__panes">
          {photos.map((photo, index) => (
            <PhotoPane
              key={photo.id}
              id={`${instanceId}-photo-${index}`}
              hintId={hintId}
              label={comparisonLabels[index]}
              photo={photo}
              index={index}
              zoom={zoom[index]}
              favorites={favorites}
              visibleInCompact={index === compactPane}
              separateZoom={!sync}
              onZoom={(value) =>
                setZoom((current) => (index === 0 ? [value, current[1]] : [current[0], value]))
              }
              viewRef={(element) => {
                viewports.current[index] = element;
              }}
              onScroll={() => syncScroll(index)}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
