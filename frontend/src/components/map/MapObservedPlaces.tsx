import SearchField from "../shared/SearchField";
import { useEffect, useMemo, useRef, useState, type RefObject, type KeyboardEvent } from "react";
import { formatMapDate, parseMapDate } from "./mapDates";
import { ModeSwitch } from "../shared/ModeSwitch";
import { Icon } from "../shared/Icon";
import { API_BASE, apiFetch, readApiError } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import LoadingStatus from "../shared/LoadingStatus";
import { findNearbyPlace, loadJourneyPlaces, type JourneyPlace } from "./journeyPlaces";
import type { TravelHome } from "./journeyTrips";
import type { MapBounds } from "./WorldMap";
import "./MapObservedPlaces.css";

type SearchMode = "place" | "day" | "trip";

type Cell = {
  latitude: number;
  longitude: number;
  photo_count: number;
  year_counts: Record<string, number>;
};

type PlaceYear = { count: number; bounds: MapBounds };
export type ObservedPlace = TravelHome & { count: number; bounds: MapBounds };
export type ObservedPlacePeriod = { from: string; to: string };
type PlaceGroup = ObservedPlace & { years: Record<string, PlaceYear> };
type PlacePage = {
  scope: string;
  revision: number;
  groups: ReadonlyMap<string, PlaceGroup>;
  nextOffset: number | null;
};

const PAGE_SIZE = 300;
const RESULTS_PER_PAGE = 30;
const coord = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 2 });
const nameKey = (value: string) =>
  value
    .toLocaleLowerCase("de")
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .replace(/ß/g, "ss");
function placeRank(name: string, term: string) {
  if (!term) return 0;
  const transliterated = name
    .toLocaleLowerCase("de")
    .replace(/ä/g, "ae")
    .replace(/ö/g, "oe")
    .replace(/ü/g, "ue");
  const variants = [nameKey(name), nameKey(transliterated)];
  if (variants.includes(term)) return 0;
  if (variants.some((value) => value.startsWith(term))) return 1;
  return variants.some((value) => value.includes(term)) ? 2 : -1;
}

const photoCount = (count: number) => countWithLabel(count, "Foto", "Fotos");
const wrapLongitude = (longitude: number) => ((((longitude + 180) % 360) + 360) % 360) - 180;

function cellBounds(cell: Cell, anchor: number, pad: number): MapBounds {
  const longitude = anchor + wrapLongitude(cell.longitude - anchor);
  return {
    west: longitude - pad,
    east: longitude + pad,
    south: Math.max(-90, cell.latitude - pad),
    north: Math.min(90, cell.latitude + pad),
  };
}

function union(a: MapBounds, b: MapBounds): MapBounds {
  return {
    west: Math.min(a.west, b.west),
    east: Math.max(a.east, b.east),
    south: Math.min(a.south, b.south),
    north: Math.max(a.north, b.north),
  };
}

function groupCells(
  cells: Cell[],
  locations: JourneyPlace[],
  previous?: ReadonlyMap<string, PlaceGroup>,
) {
  const groups = new Map(previous);
  for (const cell of cells) {
    const nearby = findNearbyPlace(locations, cell.latitude, cell.longitude);
    const latitude = nearby?.latitude ?? cell.latitude;
    const longitude = wrapLongitude(nearby?.longitude ?? cell.longitude);
    const name = nearby?.name ?? `${coord.format(latitude)}°, ${coord.format(longitude)}°`;
    const key = `${latitude}:${longitude}:${name}`;
    const bounds = cellBounds(cell, longitude, nearby ? 0.014 : 0.009);
    const existing = groups.get(key);
    const years = { ...existing?.years };
    for (const [year, count] of Object.entries(cell.year_counts ?? {})) {
      const yearEntry = years[year];
      years[year] = {
        count: count + (yearEntry?.count ?? 0),
        bounds: yearEntry ? union(yearEntry.bounds, bounds) : bounds,
      };
    }
    groups.set(key, {
      name,
      latitude,
      longitude,
      years,
      count: cell.photo_count + (existing?.count ?? 0),
      bounds: existing ? union(existing.bounds, bounds) : bounds,
    });
  }
  return groups;
}

interface Props {
  active: boolean;
  compact: boolean;
  searchField: RefObject<HTMLInputElement>;
  scope: string;
  onOpen: () => void;
  onClose: () => void;
  onDay: (day: string) => void;
  onTrips: (query: string) => void;
  revision: number;
  from: string;
  to: string;
  albumId: string;
  favoritesOnly?: boolean;
  onSelect: (place: ObservedPlace, period?: ObservedPlacePeriod) => void;
  onSetHome?: (place: TravelHome) => void;
}

export default function MapObservedPlaces({
  active,
  compact,
  searchField,
  scope: scopeLabel,
  onOpen,
  onClose,
  onDay,
  onTrips,
  revision,
  from,
  to,
  albumId,
  favoritesOnly = false,
  onSelect,
  onSetHome,
}: Props) {
  useEffect(() => {
    if (active && compact) searchField.current?.focus({ preventScroll: true });
  }, [active, compact, searchField]);
  const results = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<SearchMode>("place");
  // Place and trip searches share their text. The calendar keeps a separate draft.
  const [text, setText] = useState("");
  const [dateText, setDateText] = useState("");
  const query = mode === "day" ? dateText : text;
  const setQuery = mode === "day" ? setDateText : setText;
  const [pages, setPages] = useState<{ latest?: PlacePage; complete?: PlacePage }>({});
  const [manualRequest, setManualRequest] = useState<{ key: string; offset: number }>();
  const [failure, setFailure] = useState<{ key: string; offset: number; message: string }>();
  const [visibleLimit, setVisibleLimit] = useState(RESULTS_PER_PAGE);
  const [focusedPlace, setFocusedPlace] = useState<string>();
  const scope = JSON.stringify([from, to, albumId, favoritesOnly]);
  const requestKey = JSON.stringify([scope, revision]);
  const latest = pages.latest?.scope === scope ? pages.latest : undefined;
  const current = latest?.revision === revision ? latest : undefined;
  const day = parseMapDate(query);
  const looksLikeDate = /^(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2}|\d{8})$/.test(query.trim());
  const selectedMode = mode === "place" && looksLikeDate ? "day" : mode;
  const showPlaces = active && selectedMode === "place";
  const searchTerm = nameKey(query.trim());
  const searchAll = Boolean(searchTerm);
  const yearToken = /(?:^|\s)(\d{4})(?=\s|$)/.exec(searchTerm);
  const searchYear = yearToken?.[1];
  const placeTerm = yearToken ? searchTerm.replace(yearToken[0], "").trim() : searchTerm;
  // Keep exact previous results during refresh, or show partial matches on the first search.
  const complete = pages.complete?.scope === scope ? pages.complete : undefined;
  const displayed = searchAll ? (complete ?? current) : latest;
  const partialSearch = Boolean(searchAll && displayed && displayed.nextOffset !== null);
  const nextOffset = current?.nextOffset;
  const moreRequested = manualRequest?.key === requestKey && manualRequest.offset === nextOffset;
  const wantsPage = !current || searchAll || moreRequested;
  const offset = current ? current.nextOffset : 0;
  const error =
    wantsPage && failure?.key === requestKey && failure.offset === offset ? failure.message : "";
  const loading = showPlaces && wantsPage && offset !== null && !error;

  useEffect(() => {
    if (!loading || offset === null) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ offset: String(offset), limit: String(PAGE_SIZE) });
    if (from) params.set("from_date", from);
    if (to) params.set("to_date", to);
    if (albumId) params.set("album_id", albumId);
    if (favoritesOnly) params.set("favorites_only", "true");
    const request = apiFetch(`${API_BASE}/map/observed-places?${params}`, {
      signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok)
        throw new Error(await readApiError(response, "Fotoorte konnten nicht geladen werden."));
      return response.json() as Promise<{ places: Cell[]; next_offset: number | null }>;
    });
    void Promise.all([request, loadJourneyPlaces().catch(() => [])])
      .then(([data, locations]) => {
        if (controller.signal.aborted) return;
        setPages(({ latest, complete }) => {
          const priorGroups =
            offset > 0 && latest?.scope === scope && latest.revision === revision
              ? latest.groups
              : undefined;
          const page = {
            scope,
            revision,
            groups: groupCells(data.places, locations, priorGroups),
            nextOffset: data.next_offset,
          };
          return { latest: page, complete: page.nextOffset === null ? page : complete };
        });
      })
      .catch((reason) => {
        if (!controller.signal.aborted)
          setFailure({
            key: requestKey,
            offset,
            message:
              reason instanceof Error ? reason.message : "Fotoorte konnten nicht geladen werden.",
          });
      });
    return () => controller.abort();
  }, [loading, from, to, albumId, favoritesOnly, offset, scope, requestKey, revision]);

  const visible = useMemo(() => {
    if (!showPlaces || !displayed) return [];
    return [...displayed.groups]
      .flatMap(([key, place]) => {
        const year = searchYear ? place.years[searchYear] : undefined;
        if (searchYear && !year) return [];
        const rank = placeRank(place.name, placeTerm);
        return rank < 0 ? [] : [{ key, place, rank, count: year?.count ?? place.count }];
      })
      .sort(
        (a, b) =>
          a.rank - b.rank || b.count - a.count || a.place.name.localeCompare(b.place.name, "de"),
      );
  }, [displayed, showPlaces, placeTerm, searchYear]);

  const choose = (place: PlaceGroup, year = searchYear) => {
    if (partialSearch) return;
    const selectedYear = year ? place.years[year] : undefined;
    const bounds = selectedYear?.bounds ?? place.bounds;
    let period: ObservedPlacePeriod | undefined;
    if (year) {
      const start = `${year}-01-01`;
      const end = `${year}-12-31`;
      period = { from: from > start ? from : start, to: to && to < end ? to : end };
    }
    reset();
    onSelect(
      {
        name: place.name,
        latitude: place.latitude,
        longitude: place.longitude,
        bounds: { ...bounds, west: wrapLongitude(bounds.west), east: wrapLongitude(bounds.east) },
        count: selectedYear?.count ?? place.count,
      },
      period,
    );
  };

  const visibleMore = visible.length > visibleLimit;
  const moreAvailable = !searchAll && nextOffset != null && !loading && !error;
  const visiblePlaces = visible.slice(0, visibleLimit);
  const focusedResult = visible.find(({ key }) => key === focusedPlace);
  if (focusedResult && !visiblePlaces.some(({ key }) => key === focusedPlace))
    visiblePlaces.push(focusedResult);

  const reset = () => {
    setMode("place");
    setText("");
    setDateText("");
    setVisibleLimit(RESULTS_PER_PAGE);
  };
  const chooseDay = (value: string) => {
    reset();
    onDay(value);
  };
  const chooseTrip = () => {
    reset();
    onTrips(day ? formatMapDate(day) : query.trim());
  };

  const switchMode = (next: SearchMode) => {
    if (next === "day" && mode !== "day" && looksLikeDate) {
      setDateText(query);
      setText("");
    }
    if (next === "place" && mode !== "day" && looksLikeDate) setText("");
    if (mode === "day" && next === "trip" && day) setText(formatMapDate(day));
    setMode(next);
    setVisibleLimit(RESULTS_PER_PAGE);
    results.current?.scrollTo(0, 0);
    searchField.current?.focus({ preventScroll: true });
  };

  const navigate = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "Escape" && searchAll && event.target instanceof HTMLButtonElement) {
      event.preventDefault();
      event.stopPropagation();
      setQuery("");
      setVisibleLimit(RESULTS_PER_PAGE);
      searchField.current?.focus({ preventScroll: true });
      results.current?.scrollTo(0, 0);
      return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    if (event.target instanceof HTMLInputElement && event.target.type === "date") return;
    event.preventDefault();
    if (!active) return onOpen();
    const rows = Array.from(results.current?.querySelectorAll<HTMLElement>("button, input") ?? []);
    const currentIndex = rows.findIndex((row) => row === event.target);
    const next =
      event.key === "ArrowDown"
        ? currentIndex + 1
        : currentIndex < 0
          ? rows.length - 1
          : currentIndex - 1;
    (rows[next] ?? searchField.current)?.focus();
  };
  const field = (
    <div className="gps-observed-places__field" onClick={onOpen}>
      <SearchField
        pageSearch
        className="map-search-field"
        label="Fotoorte suchen"
        anchor={compact ? undefined : "map-search"}
        clearLabel="Fotoorte suchen – Suche leeren"
        placeholder={
          selectedMode === "trip"
            ? "Ort, Jahr oder Reisetitel"
            : selectedMode === "day"
              ? "TT.MM.JJJJ"
              : "Ort, Tag oder Reise"
        }
        inputRef={searchField}
        value={query}
        onKeyDown={(event) => {
          if (event.key !== "Enter" || event.nativeEvent.isComposing) return navigate(event);
          event.preventDefault();
          if (!active) onOpen();
          else if (selectedMode === "trip") chooseTrip();
          else if (day) chooseDay(day);
          else if (showPlaces && searchAll && visible.length && !partialSearch)
            choose(visible[0].place);
          else results.current?.querySelector<HTMLElement>("button, input")?.focus();
        }}
        onChange={(value) => {
          onOpen();
          setQuery(value);
          setVisibleLimit(RESULTS_PER_PAGE);
          results.current?.scrollTo(0, 0);
        }}
      />
    </div>
  );

  const dropdown = active && (
    <section
      id="gps-map-places"
      aria-label="Kartensuche"
      className="gps-page__workspace-popover gps-observed-places"
    >
      {compact && field}
      <div className="gps-observed-places__tools">
        <ModeSwitch<SearchMode>
          label="Suchbereich"
          value={selectedMode}
          options={[
            { value: "place", label: "Ort" },
            { value: "day", label: "Tag" },
            { value: "trip", label: "Reise" },
          ]}
          onChange={switchMode}
        />
        <button
          type="button"
          aria-label="Kartensuche schließen"
          title="Schließen"
          onClick={onClose}
        >
          <Icon name="close" size={16} />
        </button>
      </div>
      <div className="gps-observed-places__results" ref={results} onKeyDown={navigate}>
        {scopeLabel && selectedMode !== "day" && (
          <p className="gps-observed-places__hint gps-observed-places__scope">
            <Icon name="filter" size={16} /> <span>{scopeLabel}</span>
          </p>
        )}
        {selectedMode === "day" &&
          (day ? (
            <button
              className="gps-observed-places__action"
              type="button"
              onClick={() => chooseDay(day)}
            >
              {formatMapDate(day)} anzeigen
            </button>
          ) : (
            <form
              className="gps-observed-places__calendar"
              onSubmit={(event) => {
                event.preventDefault();
                const value = new FormData(event.currentTarget).get("day");
                if (typeof value === "string" && parseMapDate(value)) chooseDay(value);
              }}
            >
              {searchAll && (
                <p role="status" className="gps-observed-places__hint">
                  {looksLikeDate
                    ? "Ungültiges Datum. Wähle einen gültigen Tag."
                    : "Datum als TT.MM.JJJJ eingeben oder im Kalender wählen."}
                </p>
              )}
              <label>
                Aufnahmetag
                <input
                  type="date"
                  name="day"
                  required
                  key={searchAll ? "draft" : "current"}
                  defaultValue={!searchAll && from && from === to ? from : ""}
                  max="9999-12-31"
                />
              </label>
              <button type="submit">Anzeigen</button>
            </form>
          ))}
        {selectedMode === "trip" && (
          <>
            <p className="gps-observed-places__hint">
              Im Verlauf nach Ort, Jahr oder Reisetitel suchen.
            </p>
            <button type="button" className="gps-observed-places__action" onClick={chooseTrip}>
              <Icon name="history" size={16} />{" "}
              <span>
                {searchAll ? `Reisen suchen · „${query.trim()}“` : "Alle Reisen entdecken"}
              </span>
            </button>
          </>
        )}
        {showPlaces && (
          <>
            {!searchAll && (
              <p className="gps-observed-places__hint">
                Suche nach Ort oder Ort und Jahr, etwa „Paris 2025“.
              </p>
            )}
            {loading && (
              <LoadingStatus>
                {partialSearch && visible.length
                  ? "Erste Treffer gefunden. Die Auswahl ist verfügbar, sobald alle Fotoorte geprüft sind."
                  : searchAll
                    ? "Alle passenden Fotoorte werden gesucht …"
                    : "Fotoorte werden geladen …"}
              </LoadingStatus>
            )}
            <div>
              {visiblePlaces.map(({ key, place, count }) => {
                const years = searchYear ? [searchYear] : Object.keys(place.years).sort().reverse();
                const hasYearChoice =
                  years.length > 1 ||
                  (!searchYear && years.length === 1 && place.years[years[0]].count < place.count);
                return (
                  <div
                    key={key}
                    className="gps-observed-places__place"
                    onFocus={() => setFocusedPlace(key)}
                    onBlur={(event) => {
                      if (!event.currentTarget.contains(event.relatedTarget))
                        setFocusedPlace(undefined);
                    }}
                  >
                    <div className="gps-observed-places__actions">
                      <button
                        type="button"
                        className="gps-observed-places__main"
                        aria-disabled={partialSearch || undefined}
                        onClick={() => choose(place)}
                      >
                        <strong>
                          <Icon name="map" size={16} />
                          {place.name}
                        </strong>{" "}
                        <small>
                          {partialSearch ? "Fotoanzahl wird ermittelt" : photoCount(count)}
                          {years.length === 1 ? ` · ${years[0]}` : ""}
                        </small>
                      </button>
                      {onSetHome && (
                        <button
                          type="button"
                          onClick={() => onSetHome(place)}
                          aria-label={`${place.name} als Heimatort wählen`}
                        >
                          Als Heimatort
                        </button>
                      )}
                    </div>
                    {hasYearChoice && (
                      <div
                        className="gps-observed-places__years"
                        role="group"
                        aria-label={`Aufnahmejahre in ${place.name}`}
                      >
                        {years.map((year) => (
                          <button
                            type="button"
                            key={year}
                            aria-label={`${place.name} im Jahr ${year} anzeigen`}
                            aria-disabled={partialSearch || undefined}
                            onClick={() => choose(place, year)}
                          >
                            {year}
                            {!partialSearch && ` · ${photoCount(place.years[year].count)}`}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
            {error && (
              <p role="alert">
                {error}{" "}
                <button type="button" onClick={() => setFailure(undefined)}>
                  Erneut versuchen
                </button>
              </p>
            )}
            {!loading && !error && current?.nextOffset === null && visible.length === 0 && (
              <div>
                <p className="gps-observed-places__hint" role="status">
                  Keine Fotoorte gefunden.{" "}
                  {from || to || albumId || favoritesOnly
                    ? "Prüfe die aktiven Kartenfilter."
                    : "Hier erscheinen nur Fotos mit Standort."}
                </p>
                {searchAll && (
                  <>
                    <button
                      className="gps-observed-places__action"
                      type="button"
                      onClick={chooseTrip}
                    >
                      <Icon name="history" size={16} /> In Reisen weitersuchen
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        reset();
                        searchField.current?.focus();
                      }}
                    >
                      Suche zurücksetzen
                    </button>
                  </>
                )}
              </div>
            )}
            {(visibleMore || moreAvailable) && (
              <button
                type="button"
                onClick={() => {
                  if (visibleMore) setVisibleLimit((limit) => limit + RESULTS_PER_PAGE);
                  else if (nextOffset != null) {
                    setManualRequest({ key: requestKey, offset: nextOffset });
                    setVisibleLimit((limit) => limit + RESULTS_PER_PAGE);
                  }
                }}
              >
                Weitere Orte anzeigen
              </button>
            )}
          </>
        )}
      </div>
      {!compact && showPlaces && visiblePlaces.length > 0 && !partialSearch && (
        <p className="gps-observed-places__hint gps-observed-places__keys">
          ↑ ↓ Auswählen · Enter {searchAll ? "Öffnen" : "Zum Treffer"} · Esc{" "}
          {searchAll ? "Leeren" : "Schließen"}
        </p>
      )}
    </section>
  );
  return compact ? (
    dropdown
  ) : (
    <div className="gps-observed-places__anchor">
      {field}
      {dropdown}
    </div>
  );
}
