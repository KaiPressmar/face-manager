import { imageThumbnailUrl, type FaceImage } from "../../utils/api";
import { imageAspectRatiosMatch } from "../../utils/imageGeometry";

export const CARD_GAP = 6;
export const PHOTO_WINDOW_BAND = 128;
export const GROUP_HEADER_HEIGHT = 44;
export type PhotoGrouping = "none" | "year" | "month" | "day" | "folder";

const monthFormat = new Intl.DateTimeFormat("de-DE", {
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});
const dayFormat = new Intl.DateTimeFormat("de-DE", { dateStyle: "long", timeZone: "UTC" });

// Match the file-date prefix used for sorting and timeline jumps, even across time zones.
function groupKey(image: FaceImage, grouping: PhotoGrouping) {
  if (grouping === "folder") return image.directory || "";
  const date = image.created_at?.slice(0, 10);
  if (!date || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return "";
  return date.slice(0, grouping === "year" ? 4 : grouping === "month" ? 7 : 10);
}

function groupLabel(key: string, grouping: PhotoGrouping) {
  if (grouping === "folder") return key || "Ohne Ordner";
  if (!key) return "Ohne Datum";
  if (grouping === "year") return key;
  const date = Date.parse(key);
  if (!Number.isFinite(date)) return "Ohne Datum";
  return (grouping === "month" ? monthFormat : dayFormat).format(date);
}

export function photoWindowBand(top: number) {
  return Math.floor(top / PHOTO_WINDOW_BAND) * PHOTO_WINDOW_BAND;
}

type PreviewState = { w: number; h: number } | "error";
export type CachedPreview = { preview?: PreviewState; retry?: number; failureEpoch?: number };

export function galleryDimensions(image: FaceImage, preview?: PreviewState) {
  const previewSize = preview === "error" ? undefined : preview;
  const imageSize =
    image.image_width && image.image_height
      ? { w: image.image_width, h: image.image_height }
      : undefined;
  return imageSize &&
    (!previewSize ||
      image.content_hash ||
      imageAspectRatiosMatch(imageSize.w, imageSize.h, previewSize.w, previewSize.h))
    ? imageSize
    : previewSize;
}

interface PositionedPhoto {
  image: FaceImage;
  index: number;
  column: number;
  top: number;
  bottom: number;
  heading?: string;
}

export function positionPhotos(
  images: readonly FaceImage[],
  width: number,
  columnCount: number,
  previews: ReadonlyMap<string, CachedPreview>,
  grouping: PhotoGrouping = "none",
) {
  const columnWidth = Math.max(1, (width - CARD_GAP * (columnCount - 1)) / columnCount);
  const columns: PositionedPhoto[][] = Array.from({ length: columnCount }, () => []);
  const ends = columns.map(() => 0);
  const byId = new Map<number, PositionedPhoto>();
  let previousKey: string | undefined;
  let groupStart = 0;
  images.forEach((image, index) => {
    let heading: string | undefined;
    if (grouping !== "none") {
      const key = groupKey(image, grouping);
      if (key !== previousKey) {
        previousKey = key;
        groupStart = index;
        heading = groupLabel(key, grouping);
        // Every column resumes below the tallest photo of the preceding group.
        ends.fill(Math.max(...ends) + GROUP_HEADER_HEIGHT);
      }
    }
    const column = (index - groupStart) % columnCount;
    const top = ends[column];
    const size = galleryDimensions(image, previews.get(imageThumbnailUrl(image))?.preview);
    const bottom = top + Math.max(2, size ? (columnWidth * size.h) / size.w : columnWidth);
    const photo = { image, index, column, top, bottom, heading };
    columns[column].push(photo);
    byId.set(image.id, photo);
    ends[column] = bottom + CARD_GAP;
  });
  return {
    columns,
    byId,
    columnWidth,
    height: Math.max(...ends),
    shortestColumn: Math.min(...ends),
  };
}

export function photosInWindow(columns: PositionedPhoto[][], start: number, end: number) {
  return columns.flatMap((column) => {
    let first = 0;
    let remaining = column.length;
    while (first < remaining) {
      const middle = Math.floor((first + remaining) / 2);
      if (column[middle].bottom < start) first = middle + 1;
      else remaining = middle;
    }
    const visible: PositionedPhoto[] = [];
    for (let index = first; index < column.length; index += 1) {
      const photo = column[index];
      if (photo.top - (photo.heading ? GROUP_HEADER_HEIGHT : 0) > end) break;
      visible.push(photo);
    }
    return visible;
  });
}
