export const PERSON_SORTS = [
  { value: "default", label: "Standard" },
  { value: "asc", label: "Personen A–Z" },
  { value: "desc", label: "Personen Z–A" },
] as const;

export type PersonSort = (typeof PERSON_SORTS)[number]["value"];
