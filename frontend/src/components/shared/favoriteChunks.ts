import { updateFavorites } from "../../utils/favorites";

/** The backend accepts at most this many photos per favorites request. */
export const FAVORITES_REQUEST_LIMIT = 10_000;

/** Mark or unmark any number of photos, sending requests of at most 10 000 photos in sequence. */
export async function updateFavoritesChunked(imageIds: number[], favorite: boolean): Promise<void> {
  const ids = [...new Set(imageIds)];
  for (let start = 0; start < ids.length; start += FAVORITES_REQUEST_LIMIT) {
    await updateFavorites(ids.slice(start, start + FAVORITES_REQUEST_LIMIT), favorite);
  }
}
