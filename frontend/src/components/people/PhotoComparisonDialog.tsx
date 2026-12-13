import { useLayoutEffect, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import { imageFileUrl, imageThumbnailUrl } from "../../utils/api";
import FavoriteToggle from "../shared/FavoriteToggle";
import "./PhotoComparisonDialog.css";

const zoomLevels = [1, 1.5, 2, 3, 4];

function scrollFraction(view: HTMLElement) {
  return {
    x: view.scrollWidth > view.clientWidth ? view.scrollLeft / (view.scrollWidth - view.clientWidth) : .5,
    y: view.scrollHeight > view.clientHeight ? view.scrollTop / (view.scrollHeight - view.clientHeight) : .5,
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
  photo: ComparisonPhoto;
  index: number;
  zoom: number;
  onZoom: (zoom: number) => void;
  onScroll: () => void;
  viewRef: (view: HTMLDivElement | null) => void;
  favorites: boolean;
}

function PhotoPane({ photo, index, zoom, onZoom, onScroll, viewRef, favorites }: PhotoPaneProps) {
  const view = useRef<HTMLDivElement | null>(null);
  const position = useRef({ x: .5, y: .5 });
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [size, setSize] = useState<{ width: number; height: number }>();
  const [preview, setPreview] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [retry, setRetry] = useState(0);
  const name = photo.filename || `Foto ${index + 1}`;
  const fit = size ? Math.min(viewport.width / size.width, viewport.height / size.height) : 0;

  useLayoutEffect(() => {
    const scroller = view.current!;
    const measure = () => setViewport({ width: scroller.clientWidth, height: scroller.clientHeight });
    const observer = new ResizeObserver(measure);
    observer.observe(scroller);
    measure();
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    if (view.current) moveTo(view.current, position.current);
  }, [fit, zoom]);

  return <section className="photo-comparison__pane" aria-label={name}>
    <header>
      <h3 title={name}>{name}</h3>
      {favorites && <FavoriteToggle imageId={photo.id} loaded={photo.is_favorite} filename={name} variant="inline" showLabel />}
      <div className="photo-comparison__zoom" role="group" aria-label={`Zoom für ${name}`}>
        {zoomLevels.map((level) => <button key={level} type="button" aria-pressed={zoom === level}
          onClick={() => onZoom(level)}>{level === 1 ? "Einpassen" : `${level * 100} %`}</button>)}
      </div>
    </header>
    <div className="photo-comparison__viewport" ref={(element) => {
      view.current = element;
      viewRef(element);
    }} tabIndex={0} aria-label={`Bildausschnitt für ${name}`} onScroll={() => {
      if (!view.current) return;
      position.current = scrollFraction(view.current);
      onScroll();
    }}>
      {!unavailable && <img key={`${preview}/${retry}`} alt={name}
        src={preview ? imageThumbnailUrl(photo, retry || undefined) : imageFileUrl(photo.id, retry || undefined)}
        style={size ? { width: size.width * fit * zoom, height: size.height * fit * zoom } : { visibility: "hidden" }}
        onLoad={(event) => setSize({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight })}
        onError={() => {
          if (preview) setUnavailable(true);
          else setPreview(true);
        }} />}
      {unavailable && <p role="status">Für dieses Foto ist kein Bild verfügbar.</p>}
      {!size && !unavailable && <p role="status">Foto wird geladen …</p>}
    </div>
    {preview && <footer role="status">
      <span>{unavailable ? "Vorschau nicht verfügbar" : "Original nicht verfügbar · Vorschau"}</span>
      <button type="button" className="secondary-button" onClick={() => {
        setUnavailable(false);
        setPreview(false);
        setRetry(Date.now());
      }}>Original erneut laden</button>
    </footer>}
  </section>;
}

export default function PhotoComparisonDialog({ photos, onClose, favorites = false }: {
  photos: readonly [ComparisonPhoto, ComparisonPhoto];
  onClose: () => void;
  /** Show the heart per photo; only for full photo data from the library. */
  favorites?: boolean;
}) {
  const dialog = useRef<HTMLDivElement>(null);
  const viewports = useRef<Array<HTMLDivElement | null>>([]);
  const mirroredScroll = useRef<Array<{ left: number; top: number } | undefined>>([]);
  const [zoom, setZoom] = useState<[number, number]>([1, 1]);
  const [sync, setSync] = useState(false);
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

  return <div className="photo-comparison-backdrop">
    <div ref={dialog} className="photo-comparison" role="dialog" aria-modal="true" aria-label="Fotos vergleichen">
      <header className="photo-comparison__header">
        <h2>Fotos vergleichen</h2>
        <label><input type="checkbox" checked={sync} onChange={(event) => {
          setSync(event.target.checked);
          mirroredScroll.current = [];
          if (event.target.checked) {
            setZoom([zoom[0], zoom[0]]);
            if (viewports.current[0] && viewports.current[1]) moveTo(viewports.current[1], scrollFraction(viewports.current[0]));
          }
        }} /> Zoom und Ausschnitt koppeln</label>
        <small className="photo-comparison__hint">Pfeiltasten verschieben den Ausschnitt</small>
        <button type="button" className="secondary-button" onClick={onClose}>Schließen</button>
      </header>
      <div className="photo-comparison__panes">
        {photos.map((photo, index) => <PhotoPane key={photo.id} photo={photo} index={index} zoom={zoom[index]} favorites={favorites}
          onZoom={(value) => setZoom((current) => sync ? [value, value] : index === 0 ? [value, current[1]] : [current[0], value])}
          viewRef={(element) => { viewports.current[index] = element; }} onScroll={() => syncScroll(index)} />)}
      </div>
    </div>
  </div>;
}
