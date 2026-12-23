import type { PhotoAlbum } from "./photoAlbums";

const normalize = (text: string) =>
  text.toLocaleLowerCase("de").normalize("NFD").replace(/\p{M}/gu, "").replaceAll("ß", "ss");

/** Only travel dates are evidence of when the event happened. Creation dates aren't. */
export function filterAlbums(albums: readonly PhotoAlbum[], query: string) {
  const terms = normalize(query.trim()).split(/\s+/).filter(Boolean);
  if (!terms.length) return albums;
  return albums.filter(({ name, journey }) => {
    const values = [name, journey?.title];
    for (const date of [journey?.from_date, journey?.to_date]) {
      if (!date) continue;
      values.push(date, date.split("-").reverse().join("."));
    }
    const haystack = normalize(values.join(" "));
    return terms.every((term) => haystack.includes(term));
  });
}
