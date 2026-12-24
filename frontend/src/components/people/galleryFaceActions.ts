import { batchUpdateFaces, fetchImageDetail } from "../../utils/api";
import type { ManualFaceEditorSource } from "./ManualFaceEditor";
import type { FaceCorrection } from "../../utils/manualFaces";
import type { GalleryImage } from "./FullscreenImageGallery";

type Face = GalleryImage["faces"][number];

async function currentFace(image: GalleryImage, face: Face) {
  const detail = await fetchImageDetail(image.id, undefined, { resolveGeometry: true });
  const current = detail.faces.find(({ id }) => id === face.id);
  if (
    detail.id !== image.id ||
    (image.content_hash
      ? detail.content_hash !== image.content_hash
      : detail.image_path !== image.image_path) ||
    !current ||
    (image.image_width &&
      image.image_height &&
      (current.bbox_x !== face.bbox_x ||
        current.bbox_y !== face.bbox_y ||
        current.bbox_w !== face.bbox_w ||
        current.bbox_h !== face.bbox_h))
  ) {
    throw new Error(
      "Das Foto oder der Gesichtsausschnitt hat sich geändert. Öffne das Foto erneut.",
    );
  }
  return { detail, current };
}

export async function prepareCorrection(
  image: GalleryImage,
  face: Face,
  libraryId: string,
): Promise<{ source: ManualFaceEditorSource; correction: FaceCorrection }> {
  const { current, detail } = await currentFace(image, face);
  const { image_width: width, image_height: height } = detail;
  if (!width || !height) throw new Error("Die Bildgröße konnte nicht ermittelt werden.");
  const rectangle = (item: Face) => ({
    x: item.bbox_x / width,
    y: item.bbox_y / height,
    width: item.bbox_w / width,
    height: item.bbox_h / height,
  });
  return {
    correction: { id: face.id, libraryId, original: rectangle(current) },
    source: {
      imageId: image.id,
      label: image.filename || "Foto",
      contentHash: detail.content_hash,
      existing: detail.faces
        .filter((other) => other.id !== face.id && other.review_status !== "not_face")
        .map((other) => ({ ...rectangle(other), assigned: Boolean(other.person_name) })),
    },
  };
}

export async function saveGalleryFace(
  image: GalleryImage,
  face: GalleryImage["faces"][number],
  libraryId: string,
  action: "assign_person" | "mark_unknown_person",
  target?: { name: string; id?: number },
): Promise<void> {
  const name = target?.name.trim();
  if (action === "assign_person" && !name) throw new Error("Gib einen Namen ein.");
  if (!libraryId) throw new Error("Öffne das Foto erneut, um die Bibliothek zu prüfen.");

  // The batch API checks the assignment at write time. Also verify that the
  // selected region still belongs to the photo shown when editing started.
  await currentFace(image, face);
  const { id, cluster_id, review_status, person_name } = face;
  await batchUpdateFaces({
    action,
    face_ids: [id],
    expected_library_id: libraryId,
    expected_faces: [{ id, cluster_id, review_status, person_name }],
    ...(action === "assign_person" && {
      person_name: name,
      expected_target_person_id: target?.id ?? null,
    }),
  });
}
