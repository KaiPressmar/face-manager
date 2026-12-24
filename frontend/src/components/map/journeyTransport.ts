import type { JourneyStop } from "./mapData";
import { kilometers } from "./journeyTrips";

// Shared 24-unit line icons for the editor and resolution-independent print output.
export const albumTransports = {
  car: {
    label: "Auto",
    path: "M3 10.5 5.3 5.8Q5.7 5 7 5h10q1.3 0 1.7.8l2.3 4.7M2 9l2 1h16l2-1M4 10q-2 1-2 3v4h20v-4q0-2-2-3M4 17v2q0 1 1 1h1q1 0 1-1v-2m10 0v2q0 1 1 1h1q1 0 1-1v-2M5 13l2 .5m10 0 2-.5m-9 1.5h4",
  },
  motorcycle: {
    label: "Motorrad",
    path: "M8 16a3.25 3.25 0 1 1-6.5 0 3.25 3.25 0 1 1 6.5 0Zm14.5 0a3.25 3.25 0 1 1-6.5 0 3.25 3.25 0 1 1 6.5 0ZM19.25 16 15 5h-3M16.5 9H13l-3 2H7L5 9H2l3 3.75M4.75 16H12l4.5-7H20v2M10 11l2 5",
  },
  train: {
    label: "Zug",
    path: "M5 6Q5 2 12 2t7 4v9q0 3-3 3H8q-3 0-3-3ZM5 6h14M5 11h14M12 6v5M8.5 14.5H9m6 0h.5M8 18l-3 4m11-4 3 4M6.5 20h11",
  },
  plane: {
    label: "Flugzeug",
    path: "M10 8V4.5C10 1 14 1 14 4.5V8l8 5v2l-8-2v5l2.5 2v2L12 21l-4.5 1v-2l2.5-2v-5l-8 2v-2Z",
  },
  walk: {
    label: "Zu Fuß",
    path: "M16 3.5a1.75 1.75 0 1 1-3.5 0 1.75 1.75 0 1 1 3.5 0ZM5 13l2-4 5-2 3 4 4 1M12 7l-2 7 5 3 1.5 5M10 14l-2 5-4 2",
  },
  bike: {
    label: "Fahrrad",
    path: "M8.5 16a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0Zm14 0a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM5 16l3.5-7H16l-4.5 7H5M11.5 16 7 6H5m2 0h3m9 10L14.5 5H18",
  },
  boat: {
    label: "Schiff",
    path: "M5 18l-3-5 10-3 10 3-3 5M5 12V6h14v6M9 6V3h6v3m-3 4v7M2 21q3 0 5-2 5 4 10 0 2 2 5 2",
  },
} as const;
export type AlbumTransport = keyof typeof albumTransports;
type Endpoint = Pick<JourneyStop, "latitude" | "longitude" | "uncertain" | "start_utc" | "end_utc">;
export type JourneyTransportHint = "walk" | "plane" | "bike" | "train" | "road-or-rail";

const instant = (value?: string | null) =>
  value && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? Date.parse(value) : NaN;
const decimal = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });

function classify(distance: number, hours: number): JourneyTransportHint | undefined {
  const speed = distance / hours;
  // The straight line and photo gap only give a lower bound on travel speed.
  // Avoid guessing during long stops or between implausibly close timestamps.
  if (distance >= 400 && hours >= 0.75 && speed >= 420 && speed <= 1000) return "plane";
  if (
    distance >= 0.12 &&
    distance <= 3 &&
    hours >= 5 / 60 &&
    hours <= 1 &&
    speed >= 1.8 &&
    speed <= 5.5
  )
    return "walk";
  if (
    distance >= 2.5 &&
    distance <= 22 &&
    hours >= 12 / 60 &&
    hours <= 1.5 &&
    speed >= 10 &&
    speed <= 22
  )
    return "bike";
  if (distance >= 120 && speed >= 165 && speed <= 260) return "train";
  if (distance >= 25 && hours <= 8 && speed >= 50 && speed < 165) return "road-or-rail";
  return undefined;
}

export function journeyTransportSuggestion(from: Endpoint, to: Endpoint) {
  if (from.uncertain || to.uncertain) return undefined;
  const hours = (instant(to.start_utc) - instant(from.end_utc)) / 3600000;
  if (!(hours > 0 && hours <= 10)) return undefined;
  const distance = kilometers(from, to);
  const hint = classify(distance, hours);
  if (!hint) return undefined;
  const modes: AlbumTransport[] = hint === "road-or-rail" ? ["car", "motorcycle", "train"] : [hint];
  const minutes = Math.round(hours * 60);
  const duration =
    minutes < 60 ? `${minutes} Min.` : `${Math.floor(minutes / 60)} Std. ${minutes % 60} Min.`;
  return {
    hint,
    modes,
    evidence: `${decimal.format(distance)} km Luftlinie · ${duration} zwischen Fotos`,
  };
}

export function suggestJourneyTransport(from: Endpoint, to: Endpoint) {
  return journeyTransportSuggestion(from, to)?.hint;
}
