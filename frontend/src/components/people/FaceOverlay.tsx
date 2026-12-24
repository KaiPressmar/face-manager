import React from "react";
import { identityColor } from "../../utils/colors";
import { collapsedUnnamedFaces, faceLabelText, placeFaceLabels } from "../../utils/faceLabels";
import type { FaceReviewGroupKey } from "../../utils/api";
import { personAccessibleName } from "../../utils/personNameCore";
import { usePersonLabeler } from "../../utils/personNames";

export type NavigateToFaceGroup = (
  clusterId: number,
  personName?: string | null,
  groupKey?: FaceReviewGroupKey,
  assignmentFaceId?: number,
  originPhotoId?: number,
) => void;

interface Face {
  id: number;
  bbox_x: number;
  bbox_y: number;
  bbox_w: number;
  bbox_h: number;
  cluster_id: number | null;
  person_name: string | null;
  review_status: "active" | "unknown_person" | "not_face";
}

interface FaceOverlayProps {
  faces: Face[];
  naturalWidth: number;
  naturalHeight: number;
  highlightedFaceId?: number;
  previewFaceId?: number;
  disabled?: boolean;
  onOpenCrowd?: () => void;
  onEdit: (id: number) => void;
}

let measure: CanvasRenderingContext2D | null;
const labelHeight = 28;

export default function FaceOverlay({
  faces,
  naturalWidth,
  naturalHeight,
  highlightedFaceId,
  previewFaceId,
  disabled,
  onEdit,
  onOpenCrowd,
}: FaceOverlayProps) {
  const labelOf = usePersonLabeler();
  const layer = React.useRef<HTMLDivElement>(null);
  const [size, setSize] = React.useState({ width: 0, height: 0 });
  React.useLayoutEffect(() => {
    const observer = new ResizeObserver(
      ([
        {
          contentRect: { width, height },
        },
      ]) => {
        setSize({ width, height });
      },
    );
    observer.observe(layer.current!);
    return () => observer.disconnect();
  }, []);

  const positions = React.useMemo(() => {
    if (!size.width || !size.height || !naturalWidth || !naturalHeight) return null;
    measure ??= document.createElement("canvas").getContext("2d");
    if (measure) measure.font = "600 12px system-ui, sans-serif";
    const rects = faces.map((face) => {
      const label = faceLabelText(face, labelOf);
      return {
        id: face.id,
        x: (face.bbox_x / naturalWidth) * size.width,
        y: (face.bbox_y / naturalHeight) * size.height,
        width: (face.bbox_w / naturalWidth) * size.width,
        height: (face.bbox_h / naturalHeight) * size.height,
        labelWidth: Math.ceil(measure?.measureText(label).width ?? label.length * 7) + 40,
      };
    });
    // Reserve room for the current review target without changing tab order.
    rects.sort((a, b) => Number(b.id === highlightedFaceId) - Number(a.id === highlightedFaceId));
    return placeFaceLabels(rects, size.width, size.height, labelHeight);
  }, [faces, highlightedFaceId, labelOf, naturalWidth, naturalHeight, size]);

  const crowd = onOpenCrowd && collapsedUnnamedFaces(faces);
  return (
    <div ref={layer} className="face-layer">
      {faces.map((face) => {
        const pos = positions?.get(face.id);
        if (!pos) return null;
        const highlighted = face.id === highlightedFaceId;
        const top = (face.bbox_y / naturalHeight) * 100;
        const left = (face.bbox_x / naturalWidth) * 100;
        const width = (face.bbox_w / naturalWidth) * 100;
        const height = (face.bbox_h / naturalHeight) * 100;
        const archive = face.review_status === "active" ? undefined : face.review_status;
        const canEdit = !disabled;
        // "Unbekannt" is the archived review status; a face that simply has no person
        // yet must not borrow that word — it reads as a different thing entirely.
        const personLabel = faceLabelText(face, labelOf);
        const fullLabel = faceLabelText(face);
        // Same colour for box and badge, so it is obvious which label belongs to
        // which face. Keyed by person where known, so the colour also matches that
        // person's filter chip; otherwise faces of one cluster still share a colour.
        const colorKey =
          (!archive && face.person_name) ||
          (face.cluster_id !== null ? `cluster:${face.cluster_id}` : `face:${face.id}`);
        const faceColor = identityColor(colorKey);
        const spokenName = personAccessibleName(personLabel, fullLabel);
        const detailText =
          face.cluster_id === null ? fullLabel : `${fullLabel} · Gesichtsgruppe ${face.cluster_id}`;
        const center = ((left + width / 2) * size.width) / 100;
        const bottom = ((top + height) * size.height) / 100;
        const above = pos.top < (top * size.height) / 100;
        const start = above ? pos.top + labelHeight : bottom;
        const end = above ? (top * size.height) / 100 : pos.top;
        const expandLeft = center > size.width / 2;
        const labelPosition = {
          top: pos.top,
          "--label-width": `${pos.width}px`,
          height: labelHeight,
          ...(expandLeft ? { right: size.width - pos.left - pos.width } : { left: pos.left }),
          maxWidth: expandLeft ? pos.left + pos.width : size.width - pos.left,
        };
        const handleEdit = (event: React.MouseEvent) => {
          event.stopPropagation();
          if (!disabled) onEdit(face.id);
        };
        return (
          <div
            key={face.id}
            data-face-id={face.id}
            data-preview={previewFaceId === face.id || undefined}
            className={`hologram-overlay${canEdit ? " hologram-overlay--interactive" : ""}${highlighted ? " hologram-overlay--highlighted" : ""}`}
            style={{ "--face-color": faceColor } as React.CSSProperties}
          >
            <span
              className={`hologram-box${canEdit ? " hologram-box--interactive" : ""}`}
              style={{
                top: `${top}%`,
                left: `${left}%`,
                width: `${width}%`,
                height: `${height}%`,
              }}
              onClick={canEdit ? handleEdit : undefined}
              title={canEdit ? "Dieses Gesicht bearbeiten" : undefined}
              aria-hidden="true"
            />
            {!crowd?.has(face.id) && end > start && (
              <span
                className="hologram-leader"
                aria-hidden="true"
                style={{ left: center, top: start, height: end - start }}
              />
            )}
            {!crowd?.has(face.id) && (
              <button
                type="button"
                className={`hologram-label${canEdit ? " hologram-label--interactive" : ""}`}
                style={labelPosition}
                data-compact={pos.compact || undefined}
                onClick={handleEdit}
                disabled={!canEdit}
                aria-label={canEdit ? `${spokenName} – dieses Gesicht bearbeiten` : spokenName}
                title={canEdit ? `${detailText} – Dieses Gesicht bearbeiten` : detailText}
              >
                <svg
                  viewBox="0 0 20 20"
                  aria-hidden="true"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  {archive ? (
                    <path d="M3 4h14v4H3z M4 8v8h12V8 M8 11h4" />
                  ) : face.person_name ? (
                    <>
                      <circle cx="10" cy="6" r="3.25" />
                      <path d="M3.5 17a6.5 5 0 0 1 13 0" />
                    </>
                  ) : (
                    <path d="M6 6a4 4 0 1 1 6 3.5Q10 10.5 10 12 M10 16v.2" />
                  )}
                </svg>
                <span>{personLabel}</span>
              </button>
            )}
          </div>
        );
      })}
      {crowd && (
        <button
          type="button"
          className="hologram-count-chip"
          disabled={disabled}
          aria-label={`${crowd.size} Gesichter ohne Namen, Bild in Galerie öffnen`}
          onClick={onOpenCrowd}
        >
          {crowd.size} Gesichter
        </button>
      )}
    </div>
  );
}
