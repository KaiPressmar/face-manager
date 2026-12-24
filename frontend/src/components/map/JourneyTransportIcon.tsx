import { albumTransports, type AlbumTransport } from "./journeyTransport";

export function JourneyTransportIcon({ mode }: { mode: AlbumTransport }) {
  return (
    <svg
      style={{ verticalAlign: "middle" }}
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={albumTransports[mode].path} />
    </svg>
  );
}
