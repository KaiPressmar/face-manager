const paths = {
  route:
    "M5 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm0 0h12a3 3 0 0 0 0-6h-4m6 10a3 3 0 1 1 0 6 3 3 0 0 1 0-6Zm0 0H7a3 3 0 0 0 0 6h4",
  layers: "m2 8 10-5 10 5-10 5L2 8Zm0 4 10 5 10-5M2 16l10 5 10-5",
  globe:
    "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM2 12h20M12 2c-5.5 5-5.5 15 0 20 5.5-5 5.5-15 0-20Z",
  frame: "M3 9V4h5m8 0h5v5m0 6v5h-5m-8 0H3v-5M8 9h8v6H8z",
  drawArea: "M4 9V4h5m4 0h3m4 0v3M4 13v3m0 4h3m4-1 1-4 7-7 3 3-7 7-4 1Zm6-9 3 3",
  lock: "M7 10V7a5 5 0 0 1 10 0v3M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM12 14v3",
  unlock: "M7 10V7a5 5 0 0 1 10 0M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM12 14v3",
  book: "M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1Zm0 0v14M5 14l2-3 2 3M16 9h3m-3 4h3",
  minus: "M4 12h16",
  close: "M6 6l12 12M6 18 18 6",
  activity: "M2 12h5l3-9 4 18 3-9h5",
  sort: "M7 3v18m-4-4 4 4 4-4M17 21V3m-4 4 4-4 4 4",
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  photos:
    "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M3 16l5-5 5 5 3-3 5 5 M16 9a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0",
  play: "M8 5l11 7-11 7Z",
  copy: "M8 8h12v12H8z M16 4H4v12",
  suggestion: "M10 3c0 5-2 8-8 9 6 1 8 4 8 9 1-5 3-8 8-9-5-1-7-4-8-9Z M19 2v6 M16 5h6",
  inspect: "M16 16l5 5 M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0 M10 6v5 M10 14h.01",
  unknown:
    "M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M2 21a7 6 0 0 1 14 0 M17 6a2.5 2.5 0 1 1 4 2.4q-1.6 1-1.6 2.6 M19.4 14h.01",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21a8 7 0 0 1 16 0",
  people:
    "M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M2 20a7 6 0 0 1 14 0 M16 4a4 4 0 0 1 0 8 M17 15q5 1 5 5",
  map: "M12 22S4 14 4 9a8 8 0 0 1 16 0c0 5-8 13-8 13Z M15 9a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  rename: "M3 21l1-5L17 3q1-1 2 0l2 2q1 1 0 2L8 20z M14 6l4 4 M13 21h8",
  settings:
    "M10 2h4l.6 2.6 2.1 1.2 2.5-.8 2 3.5-2 1.9v3.2l2 1.9-2 3.5-2.5-.8-2.1 1.2L14 22h-4l-.6-2.6-2.1-1.2-2.5.8-2-3.5 2-1.9v-3.2l-2-1.9 2-3.5 2.5.8 2.1-1.2Z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
  filter:
    "M3 7h3m5 0h10M3 17h10m5 0h3 M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0 M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  album: "M5 3h14v18H5z M9 3v18 M12 8h4",
  select: "M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2Z M7 12l3 3 7-7",
  folder: "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z",
  heart: "M12 21 4 13C-2 6 7 0 12 6c5-6 14 0 8 7Z",
  chevron: "m6 9 6 6 6-6",
  more: "M5 12h.3m6.6 0h.3m6.6 0h.3",
  history: "M3 5v5h5 M3 10a9 9 0 1 1 1 7 M12 7v5l3 2",
  check: "M4 12l5 5L20 6",
  archive: "M3 4h18v5H3z M5 9v11h14V9 M10 13h4",
  panel: "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Z M9 4v16",
  back: "m14 6-6 6 6 6",
  forward: "m10 6 6 6-6 6",
  plus: "M12 4v16M4 12h16",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9a3 3 0 1 1 5 2.2Q12 12.5 12 14 M12 17h.01",
};
export type IconName = keyof typeof paths;

/** Decorative by design. The owning control provides its accessible name. */
export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={name === "more" ? 3.4 : 1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name]} />
    </svg>
  );
}
