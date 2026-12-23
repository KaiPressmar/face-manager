export interface GeoPhotoSelection {
  bounds?: { west: number; east: number; south: number; north: number };
  from_date?: string;
  to_date?: string;
  image_ids?: number[];
  /** Presentation marker for an exact selection from the visual search. */
  visual_search?: true | "semantic";
  /** Presentation label for the exact selection from an album suggestion. */
  album_suggestion_label?: string;
  album_id?: string;
  /** Restrict to favorite photos; removed as undefined, never false. */
  favorites_only?: true;
  import_job_id?: string;
}

export function hasGeoPhotoSelection(
  selection?: GeoPhotoSelection,
): selection is GeoPhotoSelection {
  return Boolean(
    selection &&
    (selection.bounds ||
      selection.from_date ||
      selection.to_date ||
      selection.image_ids ||
      selection.album_id ||
      selection.favorites_only ||
      selection.import_job_id),
  );
}
