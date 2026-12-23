import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useApiResource } from "../../hooks/useApiResource";
import { imageThumbnailUrl } from "../../utils/api";
import { countWithLabel, formatCount } from "../../utils/germanFormatting";
import {
  albumKindLabels,
  createPhotoAlbum,
  fetchAlbumSuggestion,
  fetchAlbumSuggestions,
  type AlbumKind,
  type AlbumSuggestion,
  type AlbumSuggestionDetail,
  type PhotoAlbum,
} from "../../utils/photoAlbums";
import { findNearbyPlace, loadJourneyPlaces, type JourneyPlace } from "../map/journeyPlaces";
import { ActionButton } from "../shared/ActionButton";
import DialogFrame from "../shared/DialogFrame";
import SearchField from "../shared/SearchField";

export interface SuggestionFilters {
  kind: AlbumKind | "";
  year?: number;
  query: string;
}

type OpenSuggestion = (id: string, label: string, imageIds: readonly number[]) => void;

interface Props {
  active: boolean;
  albums: readonly PhotoAlbum[];
  filters: SuggestionFilters;
  onFiltersChange: (filters: SuggestionFilters) => void;
  onOpenAlbum: (id: string) => void;
  onOpenSuggestion?: OpenSuggestion;
}

const dates = new Intl.DateTimeFormat("de-DE", { dateStyle: "medium", timeZone: "UTC" });
const photoCount = (count: number) => countWithLabel(count, "Foto", "Fotos");
const normalize = (value: string) =>
  value.toLocaleLowerCase("de").normalize("NFD").replace(/\p{M}/gu, "").replaceAll("ß", "ss");

function describeDates({ from_date, to_date }: AlbumSuggestion) {
  const first = dates.format(new Date(from_date));
  return from_date === to_date ? first : `${first} – ${dates.format(new Date(to_date))}`;
}

export default function AlbumSuggestions({
  active,
  albums,
  filters,
  onFiltersChange,
  onOpenAlbum,
  onOpenSuggestion,
}: Props) {
  const [opening, setOpening] = useState<{ suggestion: AlbumSuggestion; year: number }>();
  const { data, loading, error, reload } = useApiResource(
    `album-suggestions:${filters.year ?? "latest"}`,
    (signal) => fetchAlbumSuggestions(filters.year, signal),
    {
      active,
      topics: ["clusters"],
      shouldReload: (_topic, payload: { reason?: string } | null) =>
        payload?.reason === "database_import" ? "reset" : false,
    },
  );
  const [places, setPlaces] = useState<JourneyPlace[]>();
  const hasLocationHints = data?.suggestions.some(
    (suggestion) => suggestion.location_hints?.length,
  );
  useEffect(() => {
    if (!active || !hasLocationHints || places) return;
    let cancelled = false;
    void loadJourneyPlaces()
      .then((result) => {
        if (!cancelled) setPlaces(result);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [active, hasLocationHints, places]);
  const years = data?.years ?? [];
  const terms = normalize(filters.query).split(/\s+/).filter(Boolean);
  const saved = new Map(
    albums.flatMap((album) => (album.suggestion_id ? [[album.suggestion_id, album] as const] : [])),
  );
  const hits = (data?.suggestions ?? []).flatMap((suggestion) => {
    const { kind } = filters;
    const album = saved.get(suggestion.id);
    const matchesKind =
      kind === (album ? album.kind : suggestion.kind) ||
      (!album && kind === "vacation" && suggestion.possible_vacation);
    if (kind && !matchesKind) return [];
    const names = places
      ? [
          ...new Set(
            suggestion.location_hints?.flatMap(({ latitude, longitude }) => {
              const match = findNearbyPlace(places, latitude, longitude);
              return match ? [match.name] : [];
            }) ?? [],
          ),
        ]
      : [];
    const title =
      names.length > 1
        ? `${names[0]} – ${names[names.length - 1]}`
        : (names[0] ?? suggestion.title);
    const searchable = normalize(
      [album?.name, suggestion.title, describeDates(suggestion), ...names].join(" "),
    );
    return terms.every((term) => searchable.includes(term)) ? [{ ...suggestion, title }] : [];
  });
  const openAlbum = (id: string) => {
    setOpening(undefined);
    onOpenAlbum(id);
  };
  return (
    <>
      <div className="albums-tools">
        <SearchField
          pageSearch
          className="albums-search"
          label="Albumvorschlag suchen"
          placeholder="Titel, Ort oder Aufnahmedatum"
          clearLabel="Vorschlagssuche leeren"
          value={filters.query}
          onChange={(query) => onFiltersChange({ ...filters, query })}
        />
        <select
          aria-label="Vorschlagstyp"
          value={filters.kind}
          onChange={(event) =>
            onFiltersChange({ ...filters, kind: event.target.value as SuggestionFilters["kind"] })
          }
        >
          <option value="">Alle Vorschläge</option>
          <option value="event">Ereignisse</option>
          <option value="trip">Reisen</option>
          <option value="vacation">Mögliche Urlaube</option>
        </select>
        {(years.length > 0 || filters.year !== undefined) && (
          <select
            aria-label="Aufnahmejahr"
            value={filters.year ?? ""}
            onChange={(event) =>
              onFiltersChange({
                ...filters,
                year: event.target.value ? Number(event.target.value) : undefined,
              })
            }
          >
            <option value="">Neuestes Jahr{data?.year ? ` (${data.year})` : ""}</option>
            {filters.year !== undefined && !years.includes(filters.year) && (
              <option value={filters.year}>{filters.year}</option>
            )}
            {years.map((year) => (
              <option key={year} value={year}>
                {year}
              </option>
            ))}
          </select>
        )}
        {!loading && !error && (
          <span role="status">{countWithLabel(hits.length, "Vorschlag", "Vorschläge")}</span>
        )}
      </div>
      {loading && <p role="status">Albumvorschläge werden geladen …</p>}
      {error && (
        <p role="alert">
          {error} <ActionButton onClick={reload}>Erneut versuchen</ActionButton>
        </p>
      )}
      {!loading && !error && !hits.length && (
        <div className="albums-empty">
          <p>Keine passenden Albumvorschläge gefunden.</p>
          {(filters.kind || filters.query) && (
            <ActionButton onClick={() => onFiltersChange({ ...filters, kind: "", query: "" })}>
              Filter zurücksetzen
            </ActionButton>
          )}
        </div>
      )}
      {data?.truncated && (
        <p className="albums-tools">Für dieses Jahr wird eine begrenzte Auswahl angezeigt.</p>
      )}
      {!!hits.length && (
        <ul className="albums-grid" aria-label="Albumvorschläge">
          {hits.map((suggestion) => {
            const album = saved.get(suggestion.id);
            return (
              <li key={suggestion.id}>
                <button
                  type="button"
                  className="albums-cover"
                  aria-label={
                    album ? `Album ${album.name} öffnen` : `Vorschlag ${suggestion.title} prüfen`
                  }
                  onClick={() => {
                    if (album) openAlbum(album.id);
                    else if (active && data?.year != null)
                      setOpening({ suggestion, year: data.year });
                  }}
                >
                  <span>
                    <img
                      src={imageThumbnailUrl(
                        album?.cover_image_id
                          ? {
                              id: album.cover_image_id,
                              thumbnail_version: album.cover_thumbnail_version,
                            }
                          : suggestion.cover_image_id,
                      )}
                      alt=""
                      loading="lazy"
                    />
                  </span>
                  <strong>{album?.name ?? suggestion.title}</strong>
                  <small>
                    {album
                      ? "Album öffnen"
                      : `${suggestion.possible_vacation ? "Möglicher Urlaub" : albumKindLabels[suggestion.kind]} · ${photoCount(suggestion.photo_count)}`}
                  </small>
                  <small>{describeDates(suggestion)}</small>
                  {!album && <small>{suggestion.reason}</small>}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {active && opening && (
        <SuggestionDialog
          key={`${opening.year}:${opening.suggestion.id}`}
          {...opening}
          onClose={() => setOpening(undefined)}
          onOpenAlbum={openAlbum}
          onOpenSuggestion={onOpenSuggestion}
        />
      )}
    </>
  );
}

interface DialogProps {
  suggestion: AlbumSuggestion;
  year: number;
  onClose: () => void;
  onOpenAlbum: (id: string) => void;
  onOpenSuggestion?: OpenSuggestion;
}

function SuggestionDialog({
  suggestion,
  year,
  onClose,
  onOpenAlbum,
  onOpenSuggestion,
}: DialogProps) {
  const statusId = useId();
  const [pending, setPending] = useState(false);
  const { data, loading, error, reload } = useApiResource(
    `album-suggestion:${year}:${suggestion.id}`,
    (signal) => fetchAlbumSuggestion(suggestion.id, year, signal),
    {
      topics: ["clusters"],
      shouldReload: (_topic, payload: { reason?: string } | null) =>
        payload?.reason === "database_import" ? "reset" : false,
    },
  );
  return (
    <div className="photo-album-overlay">
      <DialogFrame
        title={suggestion.title}
        className="photo-album-dialog album-suggestion-dialog"
        onClose={onClose}
        busy={pending}
        describedBy={statusId}
        headerActions={
          <ActionButton disabled={pending} onClick={onClose}>
            Schließen
          </ActionButton>
        }
      >
        <p className="album-suggestion-details" id={statusId}>
          {describeDates(suggestion)} · {suggestion.reason}
        </p>
        {loading && <p role="status">Fotos werden geladen …</p>}
        {error && (
          <p role="alert">
            {error} <ActionButton onClick={reload}>Erneut versuchen</ActionButton>
          </p>
        )}
        {data && (
          <SuggestionSelection
            key={data.expected_library_id}
            detail={{ ...data, title: suggestion.title }}
            pending={pending}
            setPending={setPending}
            onSaved={onOpenAlbum}
            onOpenSuggestion={
              onOpenSuggestion &&
              ((id, title, imageIds) => {
                onClose();
                onOpenSuggestion(id, title, imageIds);
              })
            }
          />
        )}
      </DialogFrame>
    </div>
  );
}

const previewSize = 96;

function SuggestionSelection({
  detail,
  pending,
  setPending,
  onSaved,
  onOpenSuggestion,
}: {
  detail: AlbumSuggestionDetail;
  pending: boolean;
  setPending: (pending: boolean) => void;
  onSaved: (id: string) => void;
  onOpenSuggestion?: OpenSuggestion;
}) {
  const [name, setName] = useState(detail.title.slice(0, 120));
  const [kind, setKind] = useState<AlbumKind>(detail.kind);
  const [selected, setSelected] = useState(() => new Set(detail.image_ids));
  const [saveError, setSaveError] = useState("");
  const request = useRef(false);
  const optional = detail.optional_images.filter(({ id }) => !detail.image_ids.includes(id));
  const ids = [...detail.image_ids, ...optional.map(({ id }) => id)].filter((id) =>
    selected.has(id),
  );
  const inferred = new Set(detail.inferred_ids);
  const core = detail.image_ids.map((id) => ({
    id,
    reason: inferred.has(id) ? "Nach Aufnahmezeit zugeordnet" : undefined,
  }));
  const toggle = (id: number) =>
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (request.current || !ids.length || !name.trim()) return;
    request.current = true;
    setPending(true);
    setSaveError("");
    try {
      const album = await createPhotoAlbum(
        name.trim(),
        { image_ids: ids, expected_library_id: detail.expected_library_id },
        detail.kind === "trip"
          ? {
              detail: "trip",
              from_date: detail.from_date,
              to_date: detail.to_date,
              title: detail.title,
            }
          : undefined,
        { kind, suggestion_id: detail.id },
      );
      onSaved(album.id);
    } catch (error) {
      setSaveError(
        error instanceof Error ? error.message : "Das Album konnte nicht erstellt werden.",
      );
    } finally {
      request.current = false;
      setPending(false);
    }
  };

  return (
    <form className="album-suggestion-form" onSubmit={(event) => void save(event)}>
      <div className="album-suggestion-photos">
        <SuggestionPhotos
          photos={core}
          title="Vorgeschlagene Fotos"
          selected={selected}
          disabled={pending}
          onToggle={toggle}
        />
        {!!optional.length && (
          <SuggestionPhotos
            photos={optional}
            title="Mögliche Ergänzungen"
            selected={selected}
            disabled={pending}
            onToggle={toggle}
          />
        )}
      </div>
      <footer>
        <div className="album-suggestion-fields">
          <label>
            Albumname
            <input
              disabled={pending}
              required
              maxLength={120}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <label>
            Albumtyp
            <select
              disabled={pending}
              value={kind}
              onChange={(event) => setKind(event.target.value as AlbumKind)}
            >
              {Object.entries(albumKindLabels).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </div>
        {saveError && <p role="alert">{saveError}</p>}
        <div className="album-suggestion-actions">
          {onOpenSuggestion && (
            <ActionButton
              variant="quiet"
              disabled={pending || !ids.length}
              onClick={() => onOpenSuggestion(detail.id, detail.title, ids)}
            >
              Auswahl in Bilder öffnen
            </ActionButton>
          )}
          <ActionButton
            type="submit"
            variant="primary"
            disabled={pending || !name.trim() || !ids.length}
          >
            {pending ? "Wird gespeichert …" : `Album mit ${photoCount(ids.length)} erstellen`}
          </ActionButton>
        </div>
      </footer>
    </form>
  );
}

function SuggestionPhotos({
  photos,
  title,
  selected,
  disabled,
  onToggle,
}: {
  photos: readonly { id: number; reason?: string }[];
  title: string;
  selected: ReadonlySet<number>;
  disabled: boolean;
  onToggle: (id: number) => void;
}) {
  const [visible, setVisible] = useState(previewSize);
  return (
    <fieldset className="album-suggestion-group" disabled={disabled}>
      <legend>
        {title} · {formatCount(photos.length)}
      </legend>
      <ul className="album-suggestion-grid">
        {photos.slice(0, visible).map(({ id, reason }, index) => (
          <li key={id}>
            <label>
              <img src={imageThumbnailUrl(id)} alt="" loading="lazy" />
              <input
                type="checkbox"
                aria-label={`Foto ${formatCount(index + 1)} aus „${title}“${reason ? ` – ${reason}` : ""}`}
                checked={selected.has(id)}
                onChange={() => onToggle(id)}
              />
              {reason && <small>{reason}</small>}
            </label>
          </li>
        ))}
      </ul>
      {photos.length > visible && (
        <ActionButton onClick={() => setVisible((previous) => previous + previewSize)}>
          {title === "Mögliche Ergänzungen" ? "Weitere Ergänzungen zeigen" : "Weitere Fotos zeigen"}
        </ActionButton>
      )}
    </fieldset>
  );
}
