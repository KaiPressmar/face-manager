import { FaceVisibility, useFaceVisibility } from "./FaceVisibility";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ActionButton } from "../shared/ActionButton";
import DialogFrame from "../shared/DialogFrame";
import { listPersons } from "../../utils/personNames";
import {
  fetchManualFacePreview,
  fetchManualFaceSuggestions,
  saveManualFace,
  saveFaceCorrection,
  type FaceCorrection,
  type NormalizedFaceRectangle,
  type SavedManualFace,
} from "../../utils/manualFaces";
import PersonAssignment, { type PersonOption } from "../clusters/PersonAssignment";
import "./ManualFaceEditor.css";

type Point = { x: number; y: number };
type Corner = "nw" | "ne" | "sw" | "se";
type Gesture =
  | { id: number; start: Point; mode: "draw"; original: NormalizedFaceRectangle | null }
  | { id: number; start: Point; mode: "move" | Corner; original: NormalizedFaceRectangle };

const corners: Corner[] = ["nw", "ne", "sw", "se"];
const minimumSpan = 0.001;
const tapMovementLimit = 10;
const centered = { x: 0.36, y: 0.32, width: 0.28, height: 0.36 };
const arrowSteps: Record<string, Point> = {
  ArrowLeft: { x: -1, y: 0 },
  ArrowRight: { x: 1, y: 0 },
  ArrowUp: { x: 0, y: -1 },
  ArrowDown: { x: 0, y: 1 },
};
const clamp = (number: number, low: number, high: number) => Math.max(low, Math.min(high, number));
const percent = (number: number) => `${Math.round(number * 100)}\u00a0%`;

function rectangleStyle(rectangle: NormalizedFaceRectangle) {
  return {
    left: `${rectangle.x * 100}%`,
    top: `${rectangle.y * 100}%`,
    width: `${rectangle.width * 100}%`,
    height: `${rectangle.height * 100}%`,
  };
}

function pointOnImage(element: HTMLElement, clientX: number, clientY: number): Point {
  const image = element.getBoundingClientRect();
  return {
    x: clamp((clientX - image.left) / image.width, 0, 1),
    y: clamp((clientY - image.top) / image.height, 0, 1),
  };
}

function moveRectangle(rectangle: NormalizedFaceRectangle, delta: Point): NormalizedFaceRectangle {
  return {
    ...rectangle,
    x: clamp(rectangle.x + delta.x, 0, 1 - rectangle.width),
    y: clamp(rectangle.y + delta.y, 0, 1 - rectangle.height),
  };
}

function resizeRectangle(
  rectangle: NormalizedFaceRectangle,
  corner: Corner,
  delta: Point,
): NormalizedFaceRectangle {
  const right = rectangle.x + rectangle.width;
  const bottom = rectangle.y + rectangle.height;
  const x = corner.endsWith("w")
    ? clamp(rectangle.x + delta.x, 0, right - minimumSpan)
    : rectangle.x;
  const y = corner.startsWith("n")
    ? clamp(rectangle.y + delta.y, 0, bottom - minimumSpan)
    : rectangle.y;
  return {
    x,
    y,
    width: (corner.endsWith("e") ? clamp(right + delta.x, x + minimumSpan, 1) : right) - x,
    height: (corner.startsWith("s") ? clamp(bottom + delta.y, y + minimumSpan, 1) : bottom) - y,
  };
}

function rectangleBetween(start: Point, end: Point): NormalizedFaceRectangle {
  return {
    x: Math.min(start.x, end.x),
    y: Math.min(start.y, end.y),
    width: Math.abs(end.x - start.x),
    height: Math.abs(end.y - start.y),
  };
}

function rectangleForGesture(gesture: Gesture, point: Point): NormalizedFaceRectangle {
  if (gesture.mode === "draw") return rectangleBetween(gesture.start, point);
  const delta = { x: point.x - gesture.start.x, y: point.y - gesture.start.y };
  return gesture.mode === "move"
    ? moveRectangle(gesture.original, delta)
    : resizeRectangle(gesture.original, gesture.mode, delta);
}

function validRectangle(
  rectangle: NormalizedFaceRectangle | null,
): rectangle is NormalizedFaceRectangle {
  return Boolean(
    rectangle &&
    rectangle.x >= 0 &&
    rectangle.y >= 0 &&
    rectangle.width >= minimumSpan &&
    rectangle.height >= minimumSpan &&
    rectangle.x + rectangle.width <= 1 + Number.EPSILON &&
    rectangle.y + rectangle.height <= 1 + Number.EPSILON,
  );
}

export interface ManualFaceEditorSource {
  imageId: number;
  label: string;
  contentHash?: string | null;
  allowSuggestions?: boolean;
  existing: (NormalizedFaceRectangle & { assigned: boolean })[];
}

type EditorProps = {
  source: ManualFaceEditorSource;
  onClose: () => void;
} & (
  | {
      correction?: never;
      onCorrected?: never;
      onSaved: (face: SavedManualFace, name: string, rectangle: NormalizedFaceRectangle) => void;
    }
  | {
      correction: FaceCorrection;
      onSaved?: never;
      onCorrected: () => void;
    }
);

export default function ManualFaceEditor({
  source,
  onClose,
  onSaved,
  correction,
  onCorrected,
}: EditorProps) {
  const mode = useFaceVisibility();
  const instructionsId = useId();
  const coordinatesId = useId();
  const canvasRef = useRef<HTMLDivElement>(null);
  const gesture = useRef<Gesture | null>(null);
  const tapPointer = useRef<{ id: number; start: Point; moved: boolean } | null>(null);
  const savingRef = useRef(false);
  const suggestionRequest = useRef<AbortController | null>(null);
  const [photo, setPhoto] = useState<{ url: string; token: string; originalAvailable: boolean }>();
  const [dimensions, setDimensions] = useState<{ width: number; height: number } | null>(null);
  const [photoError, setPhotoError] = useState("");
  const [photoRetry, setPhotoRetry] = useState(0);
  // Some detector boxes cross an image edge. Keep the raw original for the
  // concurrency check, but only offer the visible portion for editing.
  const [initial] = useState(() => {
    if (!correction) return null;
    const { x, y, width, height } = correction.original;
    const left = clamp(x, 0, 1);
    const top = clamp(y, 0, 1);
    return {
      x: left,
      y: top,
      width: clamp(x + width, left, 1) - left,
      height: clamp(y + height, top, 1) - top,
    };
  });
  const [rectangle, setRectangle] = useState(initial);
  const [dragging, setDragging] = useState(false);
  const [tapMode, setTapMode] = useState(false);
  const [firstCorner, setFirstCorner] = useState<Point | null>(null);
  const [cornerError, setCornerError] = useState("");
  const [people, setPeople] = useState<PersonOption[]>([]);
  const [peopleStatus, setPeopleStatus] = useState<"loading" | "ready" | "error">("loading");
  const [peopleRetry, setPeopleRetry] = useState(0);
  const [suggestions, setSuggestions] = useState<NormalizedFaceRectangle[]>();
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [suggestionsLoading, setSuggestionsLoading] = useState(false);
  const [suggestionError, setSuggestionError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const ready = photo !== undefined && dimensions !== null && !photoError;
  const canAssign = ready && !dragging && !tapMode && validRectangle(rectangle);
  const changed =
    initial &&
    rectangle &&
    (["x", "y", "width", "height"] as const).some(
      (key) => Math.abs(rectangle[key] - initial[key]) > 1e-8,
    );
  const allowSuggestions =
    !correction && source.allowSuggestions !== false && photo?.originalAvailable !== false;
  const finishTapping = () => {
    tapPointer.current = null;
    setTapMode(false);
    setFirstCorner(null);
    setCornerError("");
  };

  useEffect(() => {
    const request = new AbortController();
    let url: string | undefined;
    setPhoto(undefined);
    setDimensions(null);
    setPhotoError("");
    void fetchManualFacePreview(source.imageId, request.signal)
      .then(({ blob, token, originalAvailable }) => {
        if (request.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setPhoto({ url, token, originalAvailable });
      })
      .catch((error) => {
        if (!request.signal.aborted) {
          setPhotoError(
            error instanceof Error ? error.message : "Das Foto konnte nicht sicher geladen werden.",
          );
        }
      });
    return () => {
      request.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [photoRetry, source.imageId]);

  useEffect(() => {
    if (correction) return;
    let disposed = false;
    setPeopleStatus("loading");
    void listPersons()
      .then((items) => {
        if (disposed) return;
        setPeople(items);
        setPeopleStatus("ready");
      })
      .catch(() => {
        if (!disposed) setPeopleStatus("error");
      });
    return () => {
      disposed = true;
    };
  }, [peopleRetry, correction]);

  useEffect(() => () => suggestionRequest.current?.abort(), []);

  const place = (candidate: NormalizedFaceRectangle) => {
    finishTapping();
    setRectangle(candidate);
    setShowSuggestions(false);
    setSaveError("");
    canvasRef.current?.focus({ preventScroll: true });
  };

  const toggleSuggestions = async () => {
    if (suggestionRequest.current || saving || !photo) return;
    if (suggestions) {
      setShowSuggestions((previous) => !previous);
      return;
    }
    const request = new AbortController();
    suggestionRequest.current = request;
    setSuggestionsLoading(true);
    setShowSuggestions(true);
    setSuggestionError("");
    try {
      const items = await fetchManualFaceSuggestions(source.imageId, photo.token, request.signal);
      if (!request.signal.aborted) setSuggestions(items.filter(validRectangle));
    } catch (error) {
      if (!request.signal.aborted) {
        setSuggestionError(
          error instanceof Error ? error.message : "Vorschläge konnten nicht geladen werden.",
        );
      }
    } finally {
      if (suggestionRequest.current === request) {
        suggestionRequest.current = null;
        if (!request.signal.aborted) setSuggestionsLoading(false);
      }
    }
  };

  const startPointer = (event: PointerEvent<HTMLDivElement>) => {
    if (
      !ready ||
      saving ||
      gesture.current ||
      tapPointer.current ||
      !event.isPrimary ||
      event.button !== 0 ||
      (event.target as Element).closest("button")
    )
      return;
    event.preventDefault();
    const start = pointOnImage(event.currentTarget, event.clientX, event.clientY);
    if (tapMode) {
      tapPointer.current = {
        id: event.pointerId,
        start: { x: event.clientX, y: event.clientY },
        moved: false,
      };
      event.currentTarget.focus({ preventScroll: true });
      event.currentTarget.setPointerCapture(event.pointerId);
      return;
    }
    const corner = (event.target as Element).closest<HTMLElement>("[data-corner]")?.dataset
      .corner as Corner | undefined;
    const inRectangle = (event.target as Element).closest(".manual-face-rectangle");
    gesture.current =
      rectangle && (corner || inRectangle)
        ? { id: event.pointerId, start, mode: corner ?? "move", original: rectangle }
        : { id: event.pointerId, start, mode: "draw", original: rectangle };
    setDragging(true);
    setShowSuggestions(false);
    setSaveError("");
    event.currentTarget.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const movePointer = (event: PointerEvent<HTMLDivElement>) => {
    const tap = tapPointer.current;
    if (tap?.id === event.pointerId) {
      if (Math.hypot(event.clientX - tap.start.x, event.clientY - tap.start.y) > tapMovementLimit)
        tap.moved = true;
      return;
    }
    const active = gesture.current;
    if (active?.id !== event.pointerId) return;
    setRectangle(
      rectangleForGesture(active, pointOnImage(event.currentTarget, event.clientX, event.clientY)),
    );
  };

  const endPointer = (event: PointerEvent<HTMLDivElement>, commit: boolean) => {
    const tap = tapPointer.current;
    if (tap?.id === event.pointerId) {
      tapPointer.current = null;
      if (
        !commit ||
        tap.moved ||
        Math.hypot(event.clientX - tap.start.x, event.clientY - tap.start.y) > tapMovementLimit
      )
        return;
      const point = pointOnImage(event.currentTarget, event.clientX, event.clientY);
      if (!firstCorner) {
        setFirstCorner(point);
        return;
      }
      const candidate = rectangleBetween(firstCorner, point);
      if (validRectangle(candidate)) place(candidate);
      else setCornerError("Tippe auf eine Ecke diagonal gegenüber dem ersten Punkt.");
      return;
    }
    const active = gesture.current;
    if (active?.id !== event.pointerId) return;
    gesture.current = null;
    setDragging(false);
    const candidate = commit
      ? rectangleForGesture(active, pointOnImage(event.currentTarget, event.clientX, event.clientY))
      : null;
    setRectangle(validRectangle(candidate) ? candidate : active.original);
  };

  const onCanvasKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!ready || saving || dragging || event.target !== event.currentTarget) return;
    if (tapMode) return;
    if (!rectangle && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      place(centered);
      return;
    }
    const direction = arrowSteps[event.key];
    if (!rectangle || !direction) return;
    event.preventDefault();
    const step = event.altKey ? 0.0025 : 0.01;
    const delta = { x: direction.x * step, y: direction.y * step };
    setRectangle(
      event.shiftKey ? resizeRectangle(rectangle, "se", delta) : moveRectangle(rectangle, delta),
    );
    setSaveError("");
  };

  const save = async (name?: string) => {
    if (savingRef.current || !canAssign || !photo) return;
    const box = rectangle;
    if (!box) return;
    savingRef.current = true;
    setSaving(true);
    setSaveError("");
    try {
      if (correction) {
        await saveFaceCorrection(source.imageId, correction, box, photo.token, source.contentHash);
        onCorrected();
      } else if (name) {
        const face = await saveManualFace(
          source.imageId,
          box,
          name,
          photo.token,
          source.contentHash,
        );
        onSaved(face, name, box);
      }
    } catch (error) {
      setSaveError(
        error instanceof Error ? error.message : "Die Markierung konnte nicht gespeichert werden.",
      );
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  return (
    <div className="manual-face-backdrop">
      <DialogFrame
        className="manual-face-dialog"
        title={correction ? "Gesichtsrahmen bearbeiten" : "Gesicht markieren"}
        busy={saving}
        deferEscape={(target) =>
          target instanceof HTMLElement && target.matches('[role="combobox"][aria-expanded="true"]')
        }
        onClose={tapMode ? finishTapping : onClose}
        headerActions={
          <ActionButton variant="quiet" onClick={onClose} disabled={saving}>
            Abbrechen
          </ActionButton>
        }
      >
        <div className="manual-face-content">
          <div className="manual-face-area">
            <div className="manual-face-actions">
              <h3>{correction ? "Rahmen anpassen" : "Rahmen setzen"}</h3>
              <FaceVisibility />
            </div>
            <p id={instructionsId}>
              {correction
                ? "Ziehe die Mitte oder eine Ecke. Die Zuordnung bleibt erhalten. Automatische Vergleiche entfallen für dieses Gesicht."
                : "Ziehe einen Rahmen um das Gesicht oder tippe zwei Ecken an. Du kannst den Rahmen danach verschieben und an den Ecken anpassen."}{" "}
              Pfeiltasten verschieben den Rahmen. Mit Umschalt ändern sie die Größe.
            </p>
            <div className="manual-face-actions">
              <ActionButton
                icon="drawArea"
                aria-pressed={tapMode}
                disabled={!ready || saving || dragging}
                onClick={() => {
                  if (tapMode) {
                    finishTapping();
                    return;
                  }
                  setTapMode(true);
                  setShowSuggestions(false);
                  setSaveError("");
                  canvasRef.current?.focus({ preventScroll: true });
                }}
              >
                Zwei Ecken antippen
              </ActionButton>
            </div>
            {tapMode && (
              <p id={coordinatesId} className="manual-face-coordinates" role="status">
                {cornerError ||
                  (firstCorner
                    ? "Tippe auf die diagonal gegenüberliegende Ecke."
                    : "Tippe auf die erste Ecke des Rahmens.")}
              </p>
            )}
            {!ready && (
              <p role={photoError ? "alert" : "status"}>
                {photoError || "Das Foto wird geladen …"}
              </p>
            )}
            {photoError && (
              <div className="manual-face-actions">
                <ActionButton onClick={() => setPhotoRetry((previous) => previous + 1)}>
                  Foto erneut laden
                </ActionButton>
              </div>
            )}
            {ready && !photo.originalAvailable && (
              <p className="manual-face-coordinates">Du markierst auf der lokalen Vorschau.</p>
            )}
            <div className="manual-face-stage">
              <div
                ref={canvasRef}
                role="group"
                tabIndex={ready ? 0 : -1}
                data-initial-focus={ready || undefined}
                aria-label="Foto zum Markieren"
                aria-describedby={`${instructionsId} ${coordinatesId}`}
                className="manual-face-canvas"
                style={
                  ready
                    ? {
                        width: `min(100%, ${dimensions.width}px, calc(var(--manual-face-image-height) * ${dimensions.width / dimensions.height}))`,
                      }
                    : undefined
                }
                onPointerDown={startPointer}
                onPointerMove={movePointer}
                onPointerUp={(event) => endPointer(event, true)}
                onPointerCancel={(event) => endPointer(event, false)}
                onLostPointerCapture={(event) => endPointer(event, false)}
                onKeyDown={onCanvasKeyDown}
              >
                {photo && (
                  <img
                    src={photo.url}
                    alt={source.label}
                    draggable={false}
                    className={ready ? undefined : "manual-face-image--loading"}
                    onLoad={(event) =>
                      setDimensions({
                        width: event.currentTarget.naturalWidth,
                        height: event.currentTarget.naturalHeight,
                      })
                    }
                    onError={() => setPhotoError("Die Bildvorschau konnte nicht geöffnet werden.")}
                  />
                )}
                {ready &&
                  mode !== "none" &&
                  source.existing
                    .filter((box) => validRectangle(box) && (mode === "all" || box.assigned))
                    .map((box, index) => (
                      <span
                        key={index}
                        className="manual-face-existing"
                        style={rectangleStyle(box)}
                        aria-hidden="true"
                      />
                    ))}
                {showSuggestions &&
                  suggestions?.map((candidate, index) => (
                    <button
                      key={index}
                      type="button"
                      className="manual-face-suggestion"
                      disabled={saving}
                      style={rectangleStyle(candidate)}
                      onClick={() => place(candidate)}
                      aria-label={`Vorschlag ${index + 1} übernehmen`}
                    >
                      <span aria-hidden="true">{index + 1}</span>
                    </button>
                  ))}
                {firstCorner && (
                  <span
                    className="manual-face-anchor"
                    aria-hidden="true"
                    style={{ left: `${firstCorner.x * 100}%`, top: `${firstCorner.y * 100}%` }}
                  />
                )}
                {ready && rectangle && !tapMode && (
                  <div
                    className="manual-face-rectangle"
                    style={rectangleStyle(rectangle)}
                    aria-hidden="true"
                  >
                    {corners.map((corner) => (
                      <span key={corner} data-corner={corner} />
                    ))}
                  </div>
                )}
              </div>
            </div>
            {!tapMode && (
              <p id={coordinatesId} className="manual-face-coordinates">
                {validRectangle(rectangle)
                  ? `Position: ${percent(rectangle.x)} von links, ${percent(rectangle.y)} von oben. Größe: ${percent(rectangle.width)} × ${percent(rectangle.height)}.`
                  : "Mit Enter kannst du einen Rahmen auf dem Foto platzieren."}
              </p>
            )}
            <div className="manual-face-actions">
              {correction ? (
                <>
                  <ActionButton
                    disabled={!ready || saving || dragging || (!changed && !tapMode)}
                    onClick={() => initial && place(initial)}
                  >
                    Zurücksetzen
                  </ActionButton>
                  <ActionButton
                    variant="primary"
                    icon="check"
                    disabled={!canAssign || !changed || saving}
                    onClick={() => void save()}
                  >
                    Rahmen speichern
                  </ActionButton>
                </>
              ) : (
                <ActionButton
                  icon="frame"
                  disabled={!ready || saving || dragging}
                  onClick={() => place(centered)}
                >
                  Rahmen platzieren
                </ActionButton>
              )}
              {allowSuggestions && (
                <ActionButton
                  icon="suggestion"
                  disabled={!ready || saving || suggestionsLoading}
                  onClick={() => void toggleSuggestions()}
                >
                  {suggestionsLoading
                    ? "Vorschläge werden gesucht …"
                    : showSuggestions && suggestions
                      ? "Vorschläge ausblenden"
                      : "Vorschläge anzeigen"}
                </ActionButton>
              )}
            </div>
            {showSuggestions && suggestions && !suggestions.length && (
              <p role="status">Keine Vorschläge gefunden. Du kannst den Rahmen selbst ziehen.</p>
            )}
            {suggestionError && (
              <p role="status">{suggestionError} Du kannst den Rahmen selbst ziehen.</p>
            )}
          </div>
          {!correction && (
            <div className="manual-face-assignment">
              <h3>Person wählen</h3>
              <PersonAssignment
                people={people}
                peopleStatus={peopleStatus}
                faceCount={canAssign ? 1 : 0}
                busy={saving}
                wholeGroup={false}
                onRetry={() => setPeopleRetry((previous) => previous + 1)}
                onAssign={(name) => void save(name)}
              />
            </div>
          )}
          {saving && <p role="status">Markierung wird gespeichert …</p>}
          {saveError && <p role="alert">{saveError}</p>}
        </div>
      </DialogFrame>
    </div>
  );
}
