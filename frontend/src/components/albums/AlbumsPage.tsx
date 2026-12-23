import { filterAlbums } from "../../utils/albumSearch";
import SearchField from "../shared/SearchField";
import { useState } from "react";
import { useWorkspaceNavigation } from "../../hooks/useWorkspaceNavigation";
import { usePhotoAlbums } from "../../utils/photoAlbums";
import { countWithLabel } from "../../utils/germanFormatting";
import { imageThumbnailUrl } from "../../utils/api";
import { ActionButton } from "../shared/ActionButton";
import { Icon } from "../shared/Icon";
import { SectionNavigation } from "../shared/SectionNavigation";
import AlbumPickerDialog, { AlbumLibraryDialog } from "../shared/AlbumPickerDialog";
import "./albums.css";

type View = "all" | "trips" | "drafts";
type Filters = { view: View; query: string };
const initial: Filters = { view: "all", query: "" };

interface Props {
  active: boolean;
  onOpen: (id: string) => void;
  onDraft: (id: string) => void;
}

/** Browsing an album starts with its full contents. The picker in Bilder combines filters. */
export default function AlbumsPage({ active, onOpen, onDraft }: Props) {
  const { albums, loading, error, reload } = usePhotoAlbums(active);
  const [{ view, query }, setFilters] = useState(initial);
  const [dialog, setDialog] = useState<"new" | "manage" | "nested">();
  const close = () => setDialog(undefined);
  useWorkspaceNavigation<Filters>("albums", {
    capture: () => ({ view, query }),
    restore: (state) => {
      setFilters(state ?? initial);
      close();
    },
  });
  const term = query.trim();
  const matches = filterAlbums(albums, query).filter(
    (album) => view === "all" || (view === "trips" ? album.journey : album.layout_draft),
  );
  return (
    <section className="albums-page" aria-labelledby="albums-title">
      <header>
        <h1 id="albums-title">Alben</h1>
        <div>
          {(albums.length > 0 || loading) && (
            <ActionButton
              disabled={!albums.length}
              variant="quiet"
              icon="rename"
              onClick={() => setDialog("manage")}
            >
              Alben verwalten
            </ActionButton>
          )}
          <ActionButton variant="primary" icon="plus" onClick={() => setDialog("new")}>
            Neues Album
          </ActionButton>
        </div>
      </header>
      <SectionNavigation<View>
        label="Sammlungen"
        switchLabel="Sammlung wechseln"
        threshold={465}
        current={view}
        options={[
          { value: "all", icon: "album", label: "Alle Alben" },
          { value: "trips", icon: "map", label: "Reisealben" },
          { value: "drafts", icon: "rename", label: "Fotobuchentwürfe", anchor: "album-types" },
        ]}
        onChange={(next) => setFilters({ query, view: next })}
      />
      <div className="albums-tools">
        <SearchField
          pageSearch
          className="albums-search"
          label="Album suchen"
          placeholder="Album, Reise oder Reisejahr"
          clearLabel="Albumsuche leeren"
          anchor="album-search"
          value={query}
          onChange={(query) => setFilters({ view, query })}
        />
        {!loading && !error && matches.length > 0 && (
          <span role="status">{countWithLabel(matches.length, "Album", "Alben")}</span>
        )}
      </div>
      {error && (
        <p role="alert">
          {error} <ActionButton onClick={reload}>Erneut versuchen</ActionButton>
        </p>
      )}
      {loading && !albums.length && (
        <div role="status" aria-label="Alben werden geladen">
          <div className="albums-grid albums-loading" aria-hidden="true">
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i}>
                <div className="loading-placeholder" />
                <div className="loading-placeholder" />
                <div className="loading-placeholder" />
              </div>
            ))}
          </div>
        </div>
      )}
      {!loading && !error && !matches.length && (
        <div className="albums-empty" role="status">
          <Icon name="album" size={40} />
          {term ? (
            <>
              <p>Kein passendes Album gefunden.</p>
              <ActionButton onClick={() => setFilters({ view, query: "" })}>
                Suche leeren
              </ActionButton>
            </>
          ) : view === "trips" ? (
            <p>Speichere unter „Karte“ im Verlauf eine Reise als Album.</p>
          ) : view === "drafts" ? (
            <p>Öffne ein Album auf der Karte und speichere beim Gestalten einen Fotobuchentwurf.</p>
          ) : (
            <p>
              Erstelle dein erstes Album oder wähle unter „Bilder“ mehrere Fotos aus und füge sie
              einem Album hinzu.
            </p>
          )}
        </div>
      )}
      {matches.length > 0 && (
        <ul className="albums-grid" aria-label="Deine Alben">
          {matches.map((album) => (
            <li key={album.id}>
              <button
                type="button"
                className="albums-cover"
                onClick={() => onOpen(album.id)}
                aria-label={`Album ${album.name} anzeigen`}
              >
                <span>
                  {album.cover_image_id ? (
                    <img
                      alt=""
                      loading="lazy"
                      src={imageThumbnailUrl({
                        id: album.cover_image_id,
                        thumbnail_version: album.cover_thumbnail_version,
                      })}
                    />
                  ) : (
                    <Icon name="album" size={32} />
                  )}
                </span>
                <strong>{album.name}</strong>
                <small>
                  {album.journey && "Reisealbum · "}
                  {countWithLabel(album.photo_count, "Foto", "Fotos")}
                </small>
              </button>
              {album.layout_draft && (
                <button
                  type="button"
                  className="albums-draft"
                  onClick={() => onDraft(album.id)}
                  aria-label={`Fotobuchentwurf öffnen · ${album.name}`}
                >
                  <Icon name="rename" size={16} />
                  Entwurf öffnen
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {active && (dialog === "manage" || dialog === "nested") && (
        <AlbumLibraryDialog
          manage
          {...{ albums, loading, error, reload }}
          suspended={dialog === "nested"}
          onClose={close}
          onCreate={() => setDialog("nested")}
          onDeleted={reload}
        />
      )}
      {active && (dialog === "new" || dialog === "nested") && (
        <AlbumPickerDialog
          imageIds={[]}
          onClose={() => setDialog(dialog === "nested" ? "manage" : undefined)}
          onSaved={(album) => {
            close();
            onOpen(album.id);
          }}
        />
      )}
    </section>
  );
}
