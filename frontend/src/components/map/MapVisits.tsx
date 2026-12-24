import { useEffect, useState } from "react";
import { useApiResource } from "../../hooks/useApiResource";
import { API_BASE, imageThumbnailUrl, requestJson } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import type { GeoPhotoSelection } from "../../utils/geoPhotoSelection";
import { albumKindLabels, type AlbumSuggestion, type PhotoAlbum } from "../../utils/photoAlbums";
import {
  describeSuggestion,
  isOuting,
  suggestionKind,
  SuggestionDialog,
} from "../albums/AlbumSuggestions";
import { ActionButton } from "../shared/ActionButton";
import DialogFrame from "../shared/DialogFrame";
import { loadJourneyPlaces, type JourneyPlace } from "./journeyPlaces";
import "./MapVisits.css";

type Visits = {
  years: number[];
  year: number | null;
  days: { date: string; photo_count: number; cover_image_id: number }[];
  suggestions: (AlbumSuggestion & {
    matching_count: number;
    matching_months: Record<string, number>;
  })[];
  truncated: boolean;
};

const dateFormat = new Intl.DateTimeFormat("de-DE", {
  weekday: "short",
  day: "numeric",
  month: "short",
  timeZone: "UTC",
});
const monthFormat = new Intl.DateTimeFormat("de-DE", { month: "long", timeZone: "UTC" });
const photos = (count: number) => countWithLabel(count, "Foto", "Fotos");

export default function MapVisits({
  selection,
  label,
  albums,
  onDay,
  onClose,
  onOpen,
}: {
  selection: GeoPhotoSelection;
  label: string;
  albums: readonly PhotoAlbum[];
  onDay: (date: string) => void;
  onClose: () => void;
  onOpen: (selection: GeoPhotoSelection) => void;
}) {
  const [year, setYear] = useState<number>();
  const [filter, setFilter] = useState("all");
  const [month, setMonth] = useState("");
  const [limit, setLimit] = useState(24);
  const [opening, setOpening] = useState<AlbumSuggestion>();
  const [places, setPlaces] = useState<JourneyPlace[]>();
  const { data, loading, error, reload } = useApiResource(
    JSON.stringify([selection, year]),
    (signal) =>
      requestJson<Visits>(
        API_BASE + "/geo/visits",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...selection, year }),
          signal,
        },
        "Besuche konnten nicht geladen werden.",
      ),
  );
  useEffect(() => {
    let active = true;
    void loadJourneyPlaces()
      .then((list) => {
        if (active) setPlaces(list);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);
  const current = year === undefined || data?.year === year ? data : undefined;
  const saved = new Map(albums.filter((a) => a.suggestion_id).map((a) => [a.suggestion_id, a]));
  const months = [...new Set(current?.days.map((day) => day.date.slice(0, 7)))];
  const days = current?.days.filter((day) => day.date.startsWith(month)) ?? [];
  const suggestions =
    current?.suggestions.filter(
      (s) =>
        (!month || s.matching_months[month]) &&
        (filter === "all" ||
          (filter === "outing" && isOuting(s)) ||
          filter === s.kind ||
          (filter === "vacation" && s.possible_vacation)),
    ) ?? [];
  const showDays = filter === "days" || (filter === "all" && !suggestions.length);
  const openAlbum = (id: string) => onOpen({ album_id: id });
  return (
    <>
      <div className="photo-album-overlay">
        <DialogFrame
          title="Besuche"
          className="photo-album-dialog map-visits"
          onClose={onClose}
          headerActions={<ActionButton onClick={onClose}>Schließen</ActionButton>}
        >
          <p>{label}</p>
          <div className="map-visits__filters">
            <label>
              Jahr
              <select
                value={year ?? data?.year ?? ""}
                disabled={!data?.years.length}
                onChange={(e) => {
                  setYear(Number(e.target.value));
                  setMonth("");
                  setLimit(24);
                }}
              >
                {data?.years.map((y) => (
                  <option key={y}>{y}</option>
                ))}
              </select>
            </label>
            <label>
              Monat
              <select
                value={month}
                onChange={(e) => {
                  setMonth(e.target.value);
                  setLimit(24);
                }}
              >
                <option value="">Alle</option>
                {months.map((m) => (
                  <option key={m} value={m}>
                    {monthFormat.format(new Date(m + "-01"))}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Ansicht
              <select
                value={filter}
                onChange={(e) => {
                  setFilter(e.target.value);
                  setLimit(24);
                }}
              >
                <option value="all">Vorschläge</option>
                <option value="outing">Ausflüge</option>
                <option value="trip">Reisen</option>
                <option value="vacation">Urlaube</option>
                <option value="event">Ereignisse</option>
                <option value="days">Fototage</option>
              </select>
            </label>
          </div>
          {loading && <p role="status">Besuche werden ermittelt …</p>}
          {error && (
            <p role="alert">
              {error} <ActionButton onClick={reload}>Erneut versuchen</ActionButton>
            </p>
          )}
          {current && !loading && !error && (
            <>
              {current.truncated && (
                <p role="status">Für dieses Jahr ist die Liste der Vorschläge unvollständig.</p>
              )}
              {showDays ? (
                <p>
                  {!days.length
                    ? "Keine datierten Fotos in dieser Auswahl."
                    : (filter === "all" ? "Keine passenden Vorschläge. " : "") +
                      "Wähle einen Fototag, um die Karte darauf einzugrenzen."}
                </p>
              ) : (
                <p>
                  {suggestions.length
                    ? "Zum Anlass können auch Fotos außerhalb deiner Auswahl gehören."
                    : "Keine passenden Vorschläge in dieser Auswahl."}{" "}
                  {!suggestions.length && (
                    <button
                      type="button"
                      onClick={() => {
                        setFilter("days");
                        setLimit(24);
                      }}
                    >
                      Fototage anzeigen
                    </button>
                  )}
                </p>
              )}
              <div className="map-visits__list" key={JSON.stringify([year, month, filter])}>
                {showDays
                  ? days.slice(0, limit).map((day) => (
                      <button key={day.date} type="button" onClick={() => onDay(day.date)}>
                        <img src={imageThumbnailUrl(day.cover_image_id)} alt="" loading="lazy" />
                        <span>
                          <strong>{dateFormat.format(new Date(day.date))}</strong>
                          <small>{photos(day.photo_count)}</small>
                        </span>
                      </button>
                    ))
                  : suggestions.slice(0, limit).map((s) => {
                      const album = saved.get(s.id);
                      const title = album?.name ?? describeSuggestion(s, places).title;
                      const matching = month ? s.matching_months[month] : s.matching_count;
                      return (
                        <button
                          key={s.id}
                          type="button"
                          onClick={() =>
                            album ? openAlbum(album.id) : setOpening({ ...s, title })
                          }
                        >
                          <img
                            src={imageThumbnailUrl(album?.cover_image_id ?? s.cover_image_id)}
                            alt=""
                            loading="lazy"
                          />
                          <span>
                            <small>
                              {album ? "Album · " : ""}
                              {album?.kind ? albumKindLabels[album.kind] : suggestionKind(s)} ·{" "}
                              {dateFormat.formatRange(new Date(s.from_date), new Date(s.to_date))}
                              {s.kind === "event" && s.start_time && " · " + s.start_time + " Uhr"}
                            </small>
                            <strong>{title}</strong>
                            <small>
                              {album
                                ? photos(album.photo_count)
                                : matching === s.photo_count
                                  ? photos(s.photo_count)
                                  : matching + " von " + photos(s.photo_count) + " in der Auswahl"}
                            </small>
                          </span>
                        </button>
                      );
                    })}
                {(showDays ? days : suggestions).length > limit && (
                  <ActionButton onClick={() => setLimit((n) => n + 24)}>Mehr anzeigen</ActionButton>
                )}
              </div>
            </>
          )}
        </DialogFrame>
      </div>
      {opening && current?.year && (
        <SuggestionDialog
          key={opening.id}
          suggestion={opening}
          year={current.year}
          onClose={() => setOpening(undefined)}
          onOpenAlbum={openAlbum}
          onOpenSuggestion={(_, title, ids) =>
            onOpen({ image_ids: [...ids], album_suggestion_label: title })
          }
        />
      )}
    </>
  );
}
