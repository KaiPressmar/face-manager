export interface GeoPhotoSelection {
  bounds?: { west: number; east: number; south: number; north: number };
  from_date?: string;
  to_date?: string;
  image_ids?: number[];
  /** Presentation marker for an exact selection from the visual search. */
  visual_search?: true | "semantic";
  album_id?: string;
  import_job_id?: string;
}

export function hasGeoPhotoSelection(selection?: GeoPhotoSelection): selection is GeoPhotoSelection {
  return Boolean(selection && (selection.bounds || selection.from_date || selection.to_date || selection.image_ids || selection.album_id || selection.import_job_id));
}
