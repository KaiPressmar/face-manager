import { useId, useState, type MouseEventHandler } from "react";
import { imageThumbnailUrl, type MapImage } from "../../utils/api";
import FavoriteToggle from "../shared/FavoriteToggle";

export default function MapPhotoTile({
  image,
  position,
  inferred,
  onOpen,
  selection,
}: {
  image: MapImage;
  position?: number;
  inferred?: boolean;
  onOpen: MouseEventHandler<HTMLButtonElement>;
  selection?: { checked: boolean; toggle: () => void };
}) {
  const note = useId();
  const previewNote = `${note}-preview`;
  const filename = image.filename || "Foto";
  const source = imageThumbnailUrl(image);
  const [failedSource, setFailedSource] = useState("");
  const broken = failedSource === source;
  const descriptions = [inferred === undefined ? "" : note, broken ? previewNote : ""]
    .filter(Boolean)
    .join(" ");
  const content = (
    <>
      <span className="gps-page__photo-image">
        {broken ? (
          <span id={previewNote} className="gps-page__photo-preview-error">
            Vorschau nicht verfügbar
          </span>
        ) : (
          <img
            src={source}
            alt=""
            loading="lazy"
            decoding="async"
            onError={() => setFailedSource(source)}
          />
        )}
        <span className="gps-page__photo-name" title={filename}>
          {filename}
        </span>
      </span>
      {inferred !== undefined && (
        <small id={note} className="gps-page__photo-source">
          {inferred ? "Nach Aufnahmezeit zugeordnet" : "Mit gespeichertem Standort"}
        </small>
      )}
    </>
  );
  return (
    <div className="gps-page__photo-tile" data-image-id={image.id}>
      {selection ? (
        <label className="gps-page__photo gps-page__photo--selectable">
          {content}
          <input
            type="checkbox"
            checked={selection.checked}
            aria-label={`${filename} auswählen`}
            aria-describedby={descriptions || undefined}
            onChange={selection.toggle}
          />
        </label>
      ) : (
        <>
          <button
            type="button"
            className="gps-page__photo"
            data-gallery-index={position}
            aria-label={`${filename} öffnen`}
            aria-describedby={descriptions || undefined}
            onClick={onOpen}
          >
            {content}
          </button>
          <div className="gps-page__photo-favorite">
            <FavoriteToggle
              imageId={image.id}
              loaded={image.is_favorite}
              filename={filename}
              variant="overlay"
            />
          </div>
        </>
      )}
    </div>
  );
}
