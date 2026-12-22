import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import DialogFrame from "./DialogFrame";
import { imageThumbnailUrl } from "../../utils/api";
import type { GeoPhotoSelection } from "../../utils/geoPhotoSelection";
import {
  addPhotoAlbumImages,
  createPhotoAlbum,
  deletePhotoAlbum,
  snapshotAlbumPhotos,
  updatePhotoAlbum,
  usePhotoAlbums,
  type AlbumJourney,
  type AlbumPhotos,
  type PhotoAlbum,
} from "../../utils/photoAlbums";
import "./AlbumPickerDialog.css";

const albumNameLimit = 120;
const numbers = new Intl.NumberFormat("de-DE");
const journeyDates = new Intl.DateTimeFormat("de-DE", { dateStyle: "medium", timeZone: "UTC" });
const photoCountLabel = (count: number) =>
  `${numbers.format(count)} ${count === 1 ? "Foto" : "Fotos"}`;

function journeyPeriod(journey: AlbumJourney) {
  const dates = [journey.from_date, journey.to_date].flatMap((value) => {
    if (!value) return [];
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? [journeyDates.format(date)] : [];
  });
  return [...new Set(dates)].join(" – ");
}

function AlbumDialog({
  title,
  onClose,
  pending,
  suspended = false,
  focusClose = true,
  children,
}: {
  title: string;
  onClose: () => void;
  pending: boolean;
  suspended?: boolean;
  focusClose?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="photo-album-overlay" {...(suspended ? { inert: "" } : {})}>
      <DialogFrame
        title={title}
        className="photo-album-dialog"
        onClose={onClose}
        busy={pending}
        headerActions={
          <button
            type="button"
            data-initial-focus={focusClose ? true : undefined}
            disabled={pending}
            onClick={onClose}
          >
            Schließen
          </button>
        }
      >
        {children}
      </DialogFrame>
    </div>
  );
}

interface AlbumPickerProps {
  imageIds?: readonly number[];
  selection?: GeoPhotoSelection;
  scopeLabel?: string;
  initialAlbumId?: string;
  initialName?: string;
  journey?: AlbumJourney;
  onClose: () => void;
  /** `created` tells a new album from photos added to an existing one. */
  onSaved?: (album: PhotoAlbum, info: { created: boolean }) => void;
}

export default function AlbumPickerDialog({
  imageIds,
  selection,
  scopeLabel,
  initialAlbumId,
  initialName,
  journey,
  onClose,
  onSaved,
}: AlbumPickerProps) {
  const [snapshot, setSnapshot] = useState<{
    selection: GeoPhotoSelection;
    photos: Required<AlbumPhotos>;
  }>();
  const [selectionError, setSelectionError] = useState("");
  const [retrySelection, setRetrySelection] = useState(0);
  useEffect(() => {
    if (!selection) return;
    const controller = new AbortController();
    void snapshotAlbumPhotos(selection, controller.signal)
      .then((photos) => {
        if (!controller.signal.aborted) setSnapshot({ selection, photos });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setSelectionError(error.message);
      });
    return () => controller.abort();
  }, [selection, retrySelection]);

  const photos: AlbumPhotos | undefined = selection
    ? snapshot?.selection === selection
      ? snapshot.photos
      : undefined
    : imageIds?.length
      ? { image_ids: imageIds }
      : undefined;
  const count = photos?.image_ids.length;
  const existingAlbumPicker = Boolean((selection || photos) && !journey);
  const { albums, loading, error, reload } = usePhotoAlbums(existingAlbumPicker);
  const [choice, setChoice] = useState<string | undefined>(
    initialAlbumId ?? (journey ? "" : undefined),
  );
  const [name, setName] = useState(initialName?.slice(0, albumNameLimit) ?? "");
  const [pending, setPending] = useState(false);
  const [saveError, setSaveError] = useState("");
  const request = useRef(false);
  const destination = existingAlbumPicker
    ? (choice ?? (!loading && !error && !albums.length ? "" : undefined))
    : "";
  const creating = destination === "";
  const validDestination = creating
    ? Boolean(name.trim())
    : albums.some((album) => album.id === destination);
  const canSave = !pending && validDestination && (selection ? Boolean(count) : count !== 0);
  const createLabel = journey ? "Reisealbum erstellen" : "Album erstellen";
  const title = existingAlbumPicker ? "Zum Album hinzufügen" : createLabel;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (request.current || !canSave) return;
    request.current = true;
    setPending(true);
    setSaveError("");
    try {
      const created = !(photos && destination);
      const album = created
        ? await createPhotoAlbum(name.trim(), photos, journey)
        : await addPhotoAlbumImages(destination, photos!);
      onSaved?.(album, { created });
      onClose();
    } catch (error) {
      setSaveError(
        error instanceof Error ? error.message : "Das Album konnte nicht gespeichert werden.",
      );
    } finally {
      request.current = false;
      setPending(false);
    }
  };

  return (
    <AlbumDialog title={title} onClose={onClose} pending={pending} focusClose={false}>
      <form className="photo-album-form" onSubmit={(event) => void save(event)}>
        {scopeLabel && <p>{scopeLabel}</p>}
        {count !== undefined && (
          <p>{count === 0 ? "Keine Fotos in diesem Bereich." : photoCountLabel(count)}</p>
        )}
        {selection && !photos && !selectionError && <p role="status">Fotoauswahl wird geladen …</p>}
        {selectionError && (
          <p role="alert">
            {selectionError}{" "}
            <button
              type="button"
              onClick={() => {
                setSelectionError("");
                setRetrySelection((attempt) => attempt + 1);
              }}
            >
              Erneut versuchen
            </button>
          </p>
        )}
        {existingAlbumPicker && !albums.length && loading && (
          <p role="status">Alben werden geladen …</p>
        )}
        {existingAlbumPicker && error && (
          <p role="alert">
            {error}{" "}
            <button type="button" onClick={reload}>
              Erneut versuchen
            </button>
          </p>
        )}
        {existingAlbumPicker && (
          <label>
            <span id="photo-album-destination">Zielalbum</span>
            <select
              aria-labelledby="photo-album-destination"
              data-initial-focus
              disabled={pending}
              value={destination ?? "choose"}
              onChange={(event) => setChoice(event.target.value)}
            >
              <option value="choose" disabled>
                Album auswählen
              </option>
              <option value="">Neues Album</option>
              {albums.map((album) => (
                <option key={album.id} value={album.id}>
                  {album.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {creating && (
          <label>
            Albumname
            <input
              data-initial-focus={existingAlbumPicker ? undefined : true}
              disabled={pending}
              required
              maxLength={albumNameLimit}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
        )}
        {saveError && <p role="alert">{saveError}</p>}
        <footer>
          <button type="submit" className="neon-button" disabled={!canSave}>
            {pending ? "Wird gespeichert …" : creating ? createLabel : "Fotos hinzufügen"}
          </button>
        </footer>
      </form>
    </AlbumDialog>
  );
}

interface AlbumLibraryProps {
  albums: readonly PhotoAlbum[];
  loading: boolean;
  error: string;
  reload: () => void;
  activeAlbumId?: string;
  suspended?: boolean;
  onClose: () => void;
  onSelect: (album?: PhotoAlbum) => void;
  onOpenDraft?: (album: PhotoAlbum) => void;
  onCreate: () => void;
  onDeleted: (id: string) => void;
}

export function AlbumLibraryDialog({
  albums,
  loading,
  error,
  reload,
  activeAlbumId,
  suspended,
  onClose,
  onSelect,
  onOpenDraft,
  onCreate,
  onDeleted,
}: AlbumLibraryProps) {
  const [editing, setEditing] = useState<string>();
  const [name, setName] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [pending, setPending] = useState(false);
  const [saveError, setSaveError] = useState("");
  const request = useRef(false);

  const save = async (submit: () => Promise<unknown>, after?: () => void) => {
    if (request.current) return;
    request.current = true;
    setPending(true);
    setSaveError("");
    try {
      await submit();
      setEditing(undefined);
      setConfirmDelete(false);
      after?.();
    } catch (error) {
      setSaveError(
        error instanceof Error ? error.message : "Das Album konnte nicht gespeichert werden.",
      );
    } finally {
      request.current = false;
      setPending(false);
    }
  };

  return (
    <AlbumDialog title="Fotoalben" onClose={onClose} pending={pending} suspended={suspended}>
      <div className="photo-album-library">
        <div className="photo-album-library__toolbar">
          {activeAlbumId && (
            <button type="button" disabled={pending} onClick={() => onSelect()}>
              Alle Fotos anzeigen
            </button>
          )}
          <button type="button" className="neon-button" disabled={pending} onClick={onCreate}>
            Neues Album
          </button>
        </div>
        {loading && albums.length === 0 && <p role="status">Alben werden geladen …</p>}
        {error && (
          <p role="alert">
            {error}{" "}
            <button type="button" onClick={reload}>
              Erneut versuchen
            </button>
          </p>
        )}
        {!loading && !error && !albums.length && (
          <p>Noch keine Alben. Wähle Fotos aus oder eröffne ein leeres Album.</p>
        )}
        <ul aria-label="Deine Alben">
          {albums.map((album) => (
            <li key={album.id}>
              <div className="photo-album-library__item">
                {album.cover_image_id && (
                  <img
                    src={imageThumbnailUrl({
                      id: album.cover_image_id,
                      thumbnail_version: album.cover_thumbnail_version,
                    })}
                    alt=""
                    loading="lazy"
                  />
                )}
                <div className="photo-album-library__metadata">
                  <strong>{album.name}</strong>
                  <small>
                    {[
                      album.journey && "Reisealbum",
                      photoCountLabel(album.photo_count),
                      album.journey && journeyPeriod(album.journey),
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                </div>
                <button
                  type="button"
                  onClick={() => onSelect(album)}
                  disabled={pending}
                  aria-label={`Album ${album.name} anzeigen`}
                >
                  Anzeigen
                </button>
                <button
                  type="button"
                  disabled={pending}
                  aria-expanded={editing === album.id}
                  aria-label={`Album ${album.name} bearbeiten`}
                  onClick={() => {
                    setEditing(editing === album.id ? undefined : album.id);
                    setName(album.name);
                    setConfirmDelete(false);
                    setSaveError("");
                  }}
                >
                  Bearbeiten
                </button>
              </div>
              {album.layout_draft && onOpenDraft && (
                <div className="photo-album-library__draft">
                  <button
                    type="button"
                    onClick={() => onOpenDraft(album)}
                    disabled={pending}
                    aria-label={`Fotobuchentwurf öffnen · ${album.name}`}
                  >
                    Fotobuchentwurf öffnen
                  </button>
                </div>
              )}
              {editing === album.id && (
                <div className="photo-album-library__editing">
                  {confirmDelete ? (
                    <>
                      <p>
                        „{album.name}“ und seine Auswahl löschen? Die Fotos bleiben in der
                        Bibliothek.
                      </p>
                      <button
                        type="button"
                        disabled={pending}
                        onClick={() => setConfirmDelete(false)}
                      >
                        Zurück
                      </button>
                      <button
                        type="button"
                        className="photo-album-delete"
                        disabled={pending}
                        onClick={() =>
                          void save(
                            () => deletePhotoAlbum(album.id),
                            () => onDeleted(album.id),
                          )
                        }
                      >
                        Album endgültig löschen
                      </button>
                    </>
                  ) : (
                    <form
                      className="photo-album-form"
                      onSubmit={(event) => {
                        event.preventDefault();
                        if (name.trim() && name.trim() !== album.name)
                          void save(() => updatePhotoAlbum(album.id, { name: name.trim() }));
                      }}
                    >
                      <label>
                        Albumname{" "}
                        <input
                          disabled={pending}
                          required
                          maxLength={albumNameLimit}
                          value={name}
                          onChange={(event) => setName(event.target.value)}
                        />
                      </label>
                      <footer>
                        <button
                          type="button"
                          className="photo-album-delete"
                          disabled={pending}
                          onClick={() => setConfirmDelete(true)}
                        >
                          Album löschen …
                        </button>
                        <button
                          type="submit"
                          className="neon-button"
                          disabled={pending || !name.trim() || name.trim() === album.name}
                        >
                          Name speichern
                        </button>
                      </footer>
                    </form>
                  )}
                  {saveError && <p role="alert">{saveError}</p>}
                </div>
              )}
            </li>
          ))}
        </ul>
      </div>
    </AlbumDialog>
  );
}
