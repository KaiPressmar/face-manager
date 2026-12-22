import { fetchJourney, omitInferredPhotos, type JourneyDetail } from "./mapData";
import { parseMapDate } from "./mapDates";
import { applyTripSelection } from "./journeyTrips";
import type { MapBounds } from "./WorldMap";

export interface JourneyQuery {
  fromDate?: string;
  toDate?: string;
  bounds?: MapBounds;
  detail: JourneyDetail;
}

export interface MapDraftSource {
  bounds: MapBounds;
  viewport: MapBounds;
  hasSelection: boolean;
  /** Only favorites; absent in drafts saved before the favorites filter. */
  favoritesOnly?: true;
  fromDate?: string;
  toDate?: string;
  journey?: JourneyQuery & { includeInferred: boolean };
  trip?: JourneyQuery & { firstStopId: string; lastStopId: string };
}

export function readMapBounds(value?: MapBounds) {
  if (!value) return undefined;
  const { west, east, south, north } = value;
  if (
    ![west, east, south, north].every(Number.isFinite) ||
    west === east ||
    south >= north ||
    Math.abs(west) > 180 ||
    Math.abs(east) > 180 ||
    south < -90 ||
    north > 90
  )
    return undefined;
  return { west, east, south, north };
}

function readDates(value: { fromDate?: string; toDate?: string }) {
  const { fromDate, toDate } = value;
  const valid = (date?: string) =>
    date === undefined ||
    (typeof date === "string" && Boolean(date) && parseMapDate(date) === date);
  if (!valid(fromDate) || !valid(toDate) || (fromDate && toDate && fromDate > toDate))
    return undefined;
  return { fromDate, toDate };
}

function readJourneyQuery(value?: JourneyQuery) {
  if (!value || (value.detail !== "trip" && value.detail !== "city")) return undefined;
  const dates = readDates(value);
  const bounds = readMapBounds(value.bounds);
  if (!dates || (value.bounds && !bounds)) return undefined;
  return { ...dates, bounds, detail: value.detail };
}

export function readMapDraftSource(value: unknown): MapDraftSource | undefined {
  if (!value || typeof value !== "object") return undefined;
  const source = value as Partial<MapDraftSource>;
  const bounds = readMapBounds(source.bounds);
  const viewport = readMapBounds(source.viewport);
  const dates = readDates(source);
  if (!bounds || !viewport || !dates || typeof source.hasSelection !== "boolean") return undefined;
  const journey = readJourneyQuery(source.journey);
  const trip = readJourneyQuery(source.trip);
  if (source.journey && (!journey || typeof source.journey.includeInferred !== "boolean"))
    return undefined;
  const stopId = (id?: string) => typeof id === "string" && /^\d{1,19}$/.test(id);
  if (source.trip && (!trip || !stopId(source.trip.firstStopId) || !stopId(source.trip.lastStopId)))
    return undefined;
  return {
    ...dates,
    bounds,
    viewport,
    hasSelection: source.hasSelection,
    ...(source.favoritesOnly === true ? { favoritesOnly: true as const } : {}),
    journey:
      journey && source.journey
        ? { ...journey, includeInferred: source.journey.includeInferred }
        : undefined,
    trip:
      trip && source.trip
        ? { ...trip, firstStopId: source.trip.firstStopId, lastStopId: source.trip.lastStopId }
        : undefined,
  };
}

export async function fetchMapDraftSource(
  source: MapDraftSource,
  albumId: string,
  signal: AbortSignal,
) {
  const load = ({ fromDate, toDate, bounds, detail }: JourneyQuery) =>
    fetchJourney(
      fromDate || "",
      toDate || "",
      bounds ?? null,
      detail,
      signal,
      albumId,
      source.favoritesOnly === true,
    );
  const key = ({ fromDate, toDate, bounds, detail }: JourneyQuery) =>
    JSON.stringify([fromDate, toDate, bounds, detail]);
  const routeRequest = source.journey && load(source.journey);
  const tripRequest =
    source.trip &&
    (source.journey && key(source.journey) === key(source.trip) ? routeRequest : load(source.trip));
  const [route, trip] = await Promise.all([routeRequest, tripRequest]);
  if (route?.indexing || trip?.indexing) return { indexing: true as const };
  let imageIds: number[] | undefined;
  if (source.trip && trip) {
    const anchor = (stopId: string) => {
      const index = trip.stops.findIndex(({ id }) => id === stopId);
      return index >= 0
        ? index
        : trip.stops.findIndex(({ image_ids }) => image_ids.some((id) => String(id) === stopId));
    };
    const first = anchor(source.trip.firstStopId);
    const last = anchor(source.trip.lastStopId);
    if (first === -1 || last < first)
      throw new Error("Die gespeicherte Reiseauswahl ist nicht mehr verfügbar.");
    imageIds = trip.stops.slice(first, last + 1).flatMap((stop) => stop.image_ids);
  }
  if (!route) return { indexing: false as const, imageIds };
  let journey = source.journey?.includeInferred ? route : omitInferredPhotos(route);
  if (imageIds) journey = applyTripSelection(journey, new Set(imageIds));
  if (!journey.stops.length)
    throw new Error("In der gespeicherten Reise sind keine passenden Stopps mehr vorhanden.");
  return { indexing: false as const, journey, imageIds };
}
