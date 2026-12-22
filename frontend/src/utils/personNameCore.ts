/**
 * Pure helpers for person names. No browser or React dependency, so they can
 * be unit-tested with plain Node.
 *
 * `name` is the unique full name and the identity key everywhere. `label` is
 * the short, unique display name computed by the server.
 */

export const UNASSIGNED_PERSON_VALUE = "Unbekannt";

export interface PersonRecord {
  id: number;
  /** Unique full name; identity key for filters, assignments and history. */
  name: string;
  /** Short unique display name, computed by the server. */
  label: string;
  fullName: string;
  firstName: string | null;
  lastName: string | null;
  nickname: string | null;
  needsReview: boolean;
}

/** Server shape of one `/api/persons` entry. Fields may be missing on old servers. */
export interface ApiPerson {
  id: number;
  name: string;
  first_name?: string | null;
  last_name?: string | null;
  nickname?: string | null;
  name_needs_review?: boolean;
  label?: string | null;
}

/** Anything searchable: a record, a directory entry or a combobox option. */
export interface PersonLike {
  name: string;
  label?: string | null;
  fullName?: string | null;
  firstName?: string | null;
  lastName?: string | null;
  nickname?: string | null;
  first_name?: string | null;
  last_name?: string | null;
}

export const personKey = (name: string) => name.trim().normalize("NFC").toLocaleLowerCase("de");

/** Case- and accent-insensitive form used for searching. */
export function searchKey(value: string): string {
  return value
    .normalize("NFD")
    .replace(/\p{M}+/gu, "")
    .normalize("NFC")
    .toLocaleLowerCase("de")
    .trim();
}

function textOrNull(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

export function toPersonRecord(item: ApiPerson): PersonRecord {
  const label = textOrNull(item.label) ?? item.name;
  return {
    id: item.id,
    name: item.name,
    label,
    fullName: item.name,
    firstName: textOrNull(item.first_name),
    lastName: textOrNull(item.last_name),
    nickname: textOrNull(item.nickname),
    needsReview: item.name_needs_review === true,
  };
}

function searchFields(person: PersonLike): string[] {
  return [
    person.firstName ?? person.first_name,
    person.lastName ?? person.last_name,
    person.nickname,
    person.name,
    person.fullName,
    person.label,
  ]
    .filter((value): value is string => typeof value === "string" && value.length > 0)
    .map(searchKey);
}

/**
 * Rank of a match: 0 when every query word starts a word of some name part,
 * 1 when every word only occurs inside, `null` when a word is missing.
 */
export function personMatchRank(person: PersonLike, query: string): 0 | 1 | null {
  const tokens = searchKey(query).split(/\s+/).filter(Boolean);
  if (!tokens.length) return 0;
  const fields = searchFields(person);
  let prefix = true;
  for (const token of tokens) {
    let found = false;
    let atWordStart = false;
    for (const field of fields) {
      const index = field.indexOf(token);
      if (index < 0) continue;
      found = true;
      if (index === 0 || /[\s\-'’.]/.test(field[index - 1])) {
        atWordStart = true;
        break;
      }
      // A later occurrence may still start a word.
      let next = field.indexOf(token, index + 1);
      while (next >= 0) {
        if (/[\s\-'’.]/.test(field[next - 1])) {
          atWordStart = true;
          break;
        }
        next = field.indexOf(token, next + 1);
      }
      if (atWordStart) break;
    }
    if (!found) return null;
    if (!atWordStart) prefix = false;
  }
  return prefix ? 0 : 1;
}

/** Same rule as the server search: every query word is a substring of a name part. */
export function matchesPerson(person: PersonLike, query: string): boolean {
  return personMatchRank(person, query) !== null;
}

/** Filters by `query`; word-start matches come first, otherwise the order is kept. */
export function searchPersons<T extends PersonLike>(people: readonly T[], query: string): T[] {
  if (!searchKey(query)) return [...people];
  const ranked: Array<{ person: T; rank: number; index: number }> = [];
  people.forEach((person, index) => {
    const rank = personMatchRank(person, query);
    if (rank !== null) ranked.push({ person, rank, index });
  });
  return ranked.sort((a, b) => a.rank - b.rank || a.index - b.index).map(({ person }) => person);
}

const collator = new Intl.Collator("de", { sensitivity: "base" });

function sortText(person: PersonLike): string {
  return person.label || person.name;
}

/** Sorts by display name, then by full name for a stable order. */
export function comparePersons(a: PersonLike, b: PersonLike): number {
  return collator.compare(sortText(a), sortText(b)) || collator.compare(a.name, b.name);
}

/** Looks persons up by exact `name` first, then by normalised key. */
export class PersonIndex {
  readonly persons: readonly PersonRecord[];
  private readonly byName = new Map<string, PersonRecord>();
  private readonly byKey = new Map<string, PersonRecord>();

  constructor(persons: readonly PersonRecord[] = []) {
    this.persons = persons;
    for (const person of persons) {
      if (!this.byName.has(person.name)) this.byName.set(person.name, person);
      const key = personKey(person.name);
      if (!this.byKey.has(key)) this.byKey.set(key, person);
    }
  }

  find(name: string | null | undefined): PersonRecord | undefined {
    if (!name || name === UNASSIGNED_PERSON_VALUE) return undefined;
    return this.byName.get(name) ?? this.byKey.get(personKey(name));
  }

  label(name: string): string {
    return this.find(name)?.label ?? name;
  }
}

/** Accessible name for a control that shows a short label: "Anna M., Anna Müller". */
export function personAccessibleName(label: string, fullName: string): string {
  return label === fullName ? label : `${label}, ${fullName}`;
}

/** Monogram: initials of first and last name, else the first two letters of the base. */
export function personInitials(
  person: Pick<
    PersonLike,
    "name" | "label" | "nickname" | "firstName" | "lastName" | "first_name" | "last_name"
  >,
): string {
  const first = person.firstName ?? person.first_name ?? "";
  const last = person.lastName ?? person.last_name ?? "";
  const letter = (value: string) => Array.from(value.trim())[0] ?? "";
  const firstLetter = letter(first);
  const lastWord = last.trim().split(/\s+/).filter(Boolean).pop() ?? "";
  const lastLetter = letter(lastWord);
  if (firstLetter && lastLetter) return (firstLetter + lastLetter).toLocaleUpperCase("de");
  const base = person.nickname || first || last || person.name;
  return Array.from(base.trim()).slice(0, 2).join("").toLocaleUpperCase("de");
}

/** True when the search names the person by full name, short label or nickname. */
export function isExactPersonMatch(person: PersonLike, search: string): boolean {
  return (
    personKey(person.name) === search ||
    personKey(person.label ?? person.name) === search ||
    (person.nickname ? personKey(person.nickname) === search : false)
  );
}

export interface AssignmentTarget<T extends PersonLike> {
  /** The one person the typed name stands for: the full name, or a short name that fits exactly one person. */
  exact: T | undefined;
  /** Without an exact target: existing people the typed text matches. Creating a new person must not be the default then. */
  candidates: T[];
}

export function resolveAssignmentTarget<T extends PersonLike>(
  people: readonly T[],
  typed: string,
): AssignmentTarget<T> {
  const search = personKey(typed);
  if (!search) return { exact: undefined, candidates: [] };
  const shortMatches = people.filter((person) => isExactPersonMatch(person, search));
  const exact =
    people.find((person) => personKey(person.name) === search) ??
    (shortMatches.length === 1 ? shortMatches[0] : undefined);
  return { exact, candidates: exact ? [] : searchPersons(people, typed) };
}

export const MAX_RECENT_PERSONS = 5;

/** Puts `personId` first in `recentIds`, without duplicates, at most `limit` entries. */
export function pushRecentPersonId(
  recentIds: readonly number[],
  personId: number,
  limit = MAX_RECENT_PERSONS,
): number[] {
  return [personId, ...recentIds.filter((id) => id !== personId)].slice(0, limit);
}

/** Recently used people first (in recency order), then everyone else in the given order. */
export function orderWithRecent<T extends { id: number }>(
  people: readonly T[],
  recentIds: readonly number[],
): T[] {
  if (!recentIds.length) return [...people];
  const byId = new Map(people.map((person) => [person.id, person] as const));
  const recent: T[] = [];
  const seen = new Set<number>();
  for (const id of recentIds) {
    const person = byId.get(id);
    if (person && !seen.has(id)) {
      seen.add(id);
      recent.push(person);
    }
  }
  return recent.length
    ? [...recent, ...people.filter((person) => !seen.has(person.id))]
    : [...people];
}
