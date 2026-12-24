import SearchField from "../shared/SearchField";
import { useEffect, useMemo, useState } from "react";
import type { Journey, JourneyStop } from "./mapData";
import { describeJourneyPlaces, loadJourneyPlaces, type JourneyPlace } from "./journeyPlaces";
import { countWithLabel } from "../../utils/germanFormatting";
import { kilometers } from "./journeyTrips";
import { albumTransports, suggestJourneyTransport } from "./journeyTransport";
import { JourneyTransportIcon } from "./JourneyTransportIcon";

const numbers = new Intl.NumberFormat("de-DE");
const dates = new Intl.DateTimeFormat("de-DE", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});
const fullDate = new Intl.DateTimeFormat("de-DE", { dateStyle: "long", timeZone: "UTC" });

export function journeyTime(value: string) {
  const date = new Date(value.slice(0, 19) + "Z");
  return Number.isFinite(date.getTime()) ? dates.format(date) : value;
}

export function journeyStopLabel(stop: JourneyStop) {
  if (stop.start_utc && stop.end_utc) {
    const startOffset = Date.parse(stop.start + "Z") - Date.parse(stop.start_utc);
    const endOffset = Date.parse(stop.end + "Z") - Date.parse(stop.end_utc);
    if (stop.end < stop.start || Math.abs(startOffset - endOffset) >= 60000) {
      return `${journeyTime(stop.start_utc)} – ${journeyTime(stop.end_utc)} (UTC)`;
    }
  }
  const start = journeyTime(stop.start);
  return stop.start === stop.end ? start : `${start} – ${journeyTime(stop.end)}`;
}

interface Props {
  journey: Journey;
  onSelect: (id: string, opener: HTMLButtonElement) => void;
  stopGroup?: readonly string[];
  onClearGroup: () => void;
  areaFiltered: boolean;
  onClearArea: () => void;
  onClearDates?: () => void;
  showLegDistances?: boolean;
}

const searchable = (text: string) =>
  text
    .toLocaleLowerCase("de")
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "");

export default function MapJourney({
  journey,
  onSelect,
  stopGroup,
  onClearGroup,
  areaFiltered,
  onClearArea,
  onClearDates,
  showLegDistances,
}: Props) {
  const [places, setPlaces] = useState<readonly JourneyPlace[] | null>(null);
  const [search, setSearch] = useState("");
  const hasStops = journey.stops.length > 0;
  useEffect(() => {
    if (!hasStops) return;
    let active = true;
    void loadJourneyPlaces()
      .then((data) => {
        if (active) setPlaces(data);
      })
      .catch(() => {
        // Coordinates remain available if the optional place index cannot load.
      });
    return () => {
      active = false;
    };
  }, [hasStops]);
  const locations = useMemo(
    () => describeJourneyPlaces(journey.stops, places ?? undefined),
    [journey.stops, places],
  );
  const legs = useMemo(
    () =>
      new Map(
        journey.connections.map((leg) => [
          leg.to_stop_id,
          { fromId: leg.from_stop_id, km: kilometers(leg.from, leg.to) },
        ]),
      ),
    [journey.connections],
  );
  const words = searchable(search.trim()).split(/\s+/).filter(Boolean);
  const inGroup = useMemo(() => (stopGroup ? new Set(stopGroup) : undefined), [stopGroup]);
  const stopList = inGroup ? journey.stops.filter((stop) => inGroup.has(stop.id)) : journey.stops;
  const visibleStops = words.length
    ? stopList.filter((stop) => {
        const location = locations.get(stop.id);
        const days = [stop.start.slice(0, 10), stop.end.slice(0, 10)];
        const writtenDays = days
          .map((day) => new Date(day))
          .filter((day) => Number.isFinite(day.getTime()))
          .map((day) => fullDate.format(day));
        const text = searchable(
          [
            `Stopp ${stop.number}`,
            location?.nearby?.name,
            location?.coordinates,
            journeyStopLabel(stop),
            ...days,
            ...writtenDays,
          ]
            .filter(Boolean)
            .join(" "),
        );
        return words.every((word) => text.includes(word));
      })
    : stopList;
  const showLocationNote = !areaFiltered && journey.missing_location_count > 0;

  return (
    <div className="gps-journey">
      {journey.indexing && (
        <p className="gps-page__results-hint" role="status">
          Aufnahmezeiten werden im Hintergrund geprüft.
        </p>
      )}
      {!hasStops && (
        <div className="gps-page__empty">
          <strong>
            {areaFiltered
              ? "Keine Stopps in diesem Bereich und Zeitraum."
              : "In diesem Zeitraum gibt es keine Fotos mit Standort und Aufnahmezeit."}
          </strong>
          <div className="gps-results-actions">
            {areaFiltered && (
              <button type="button" onClick={onClearArea}>
                Bereich entfernen
              </button>
            )}
            {onClearDates && (
              <button type="button" onClick={onClearDates}>
                Alle Zeiten zeigen
              </button>
            )}
          </div>
        </div>
      )}
      {inGroup && (
        <div className="gps-journey__group">
          <p role="status">
            {countWithLabel(stopList.length, "Stopp", "Stopps")} an dieser Stelle auf der Karte
          </p>
          <button
            type="button"
            onClick={() => {
              setSearch("");
              onClearGroup();
            }}
          >
            Alle Stopps zeigen
          </button>
        </div>
      )}
      {(stopList.length >= 8 || Boolean(search)) && (
        <SearchField
          className="map-search-field"
          label="Stoppliste durchsuchen"
          clearLabel="Stoppliste durchsuchen – Suche leeren"
          placeholder="Ort, Datum oder Nr."
          value={search}
          onChange={setSearch}
        />
      )}
      {words.length > 0 && (
        <p role="status" className="gps-page__results-hint">
          {numbers.format(visibleStops.length)} von {numbers.format(stopList.length)} Stopps in der
          Liste
        </p>
      )}
      <ol aria-label="Chronologische Stopps" className="gps-journey__stops">
        {visibleStops.map((stop, index) => {
          const location = locations.get(stop.id);
          const match = location?.nearby;
          const inferredCount = stop.inferred_image_ids?.length ?? 0;
          const leg = showLegDistances && legs.get(stop.id);
          const previous = visibleStops[index - 1];
          const hint =
            leg && previous && leg.fromId === previous.id
              ? suggestJourneyTransport(previous, stop)
              : undefined;
          return (
            <li key={stop.id}>
              {index > 0 && stop.section !== visibleStops[index - 1].section && (
                <p className="gps-journey__gap">
                  {areaFiltered
                    ? "Neuer Abschnitt im gewählten Bereich"
                    : "Neuer Abschnitt im Reiseverlauf"}
                </p>
              )}
              {leg && leg.fromId === visibleStops[index - 1]?.id && (
                <p className="gps-journey__gap gps-journey__leg">
                  {hint && hint !== "road-or-rail" ? (
                    <span title="Geschätzt aus Aufnahmezeiten und Luftlinie">
                      <JourneyTransportIcon mode={hint} /> {albumTransports[hint].label} möglich
                      ·{" "}
                    </span>
                  ) : (
                    <span aria-hidden="true">↓ </span>
                  )}
                  {leg.km < 1
                    ? "Unter 1 km Luftlinie"
                    : `${numbers.format(Math.round(leg.km))} km Luftlinie`}
                </p>
              )}
              <button type="button" onClick={(event) => onSelect(stop.id, event.currentTarget)}>
                <span className="gps-journey__stop-number">
                  <span className="gps-journey__number-label">Stopp </span>
                  {stop.number}
                </span>
                <span>
                  {match && <strong>Bei {match.name}</strong>}
                  {match ? (
                    <small>{journeyStopLabel(stop)}</small>
                  ) : (
                    <strong>{journeyStopLabel(stop)}</strong>
                  )}
                  <small>
                    {match
                      ? match.distanceKm < 1
                        ? "Unter 1 km Entfernung"
                        : `Ca. ${numbers.format(Math.round(match.distanceKm))} km Entfernung`
                      : location?.coordinates}
                    {location?.sharedName && ` · ${location.coordinates}`}
                    {" · "}
                    {countWithLabel(stop.image_ids.length, "Foto", "Fotos")}
                  </small>
                  {stop.uncertain && <small>Reihenfolge unsicher</small>}
                  {inferredCount > 0 && (
                    <small>{numbers.format(inferredCount)} nach Aufnahmezeit zugeordnet</small>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      {(showLocationNote || journey.missing_time_count > 0 || journey.uncertain_count > 0) && (
        <ul className="gps-journey__notes">
          {showLocationNote && (
            <li>
              {countWithLabel(journey.missing_location_count, "Foto", "Fotos")} im Zeitraum ohne
              Standort
            </li>
          )}
          {journey.missing_time_count > 0 && (
            <li>
              {countWithLabel(journey.missing_time_count, "Foto", "Fotos")} mit Standort ohne
              zuordenbare Aufnahmezeit {areaFiltered ? "im Bereich" : "in der Bibliothek"}
            </li>
          )}
          {journey.uncertain_count > 0 && (
            <li>
              {countWithLabel(journey.uncertain_count, "Foto", "Fotos")} mit unsicherer zeitlicher
              Einordnung
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
