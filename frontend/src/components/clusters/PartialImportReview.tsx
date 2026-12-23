import { useEffect, useRef, useState } from "react";
import {
  API_BASE,
  apiFetch,
  faceCropUrl,
  fetchImageDetail,
  readApiError,
  requestJson,
  type FaceHistoryAction,
  type FaceImage,
} from "../../utils/api";
import { getVerifiedWorkspaceLibraryId } from "../../utils/events";
import { countWithLabel } from "../../utils/germanFormatting";
import { navigationHash } from "../../utils/navigation";
import { refreshPersons, usePersonStore } from "../../utils/personNames";
import FullscreenImageGallery from "../people/FullscreenImageGallery";
import PersonAssignmentDialog from "./PersonAssignmentDialog";
import ReviewActionPopover from "./ReviewActionPopover";
import "./partial-import-review.css";

type ImportAction = "assign_person" | "mark_unknown_person" | "mark_not_face";

interface ImportedFace {
  id: number;
  image_id: number;
  revision: string;
}

interface ImportedPage {
  library_id: string;
  review_ready: boolean;
  items: ImportedFace[];
  next_after: string | null;
}

function ImportedFaceOption({
  face,
  index,
  checked,
  onChecked,
  onView,
}: {
  face: ImportedFace;
  index: number;
  checked: boolean;
  onChecked: (checked: boolean) => void;
  onView: (trigger: HTMLButtonElement) => void;
}) {
  const [preview, setPreview] = useState<"loading" | "loaded" | "failed">("loading");
  const [retry, setRetry] = useState(0);
  return (
    <div className="partial-import-review__face">
      <button
        type="button"
        className="partial-import-review__original"
        disabled={preview !== "loaded"}
        onClick={(event) => onView(event.currentTarget)}
        aria-label={`Original zu Gesicht ${index + 1} ansehen`}
      >
        {preview !== "failed" && (
          <img
            key={retry}
            src={faceCropUrl(face.id, retry || undefined)}
            alt=""
            loading="lazy"
            onLoad={() => setPreview("loaded")}
            onError={() => {
              setPreview("failed");
              onChecked(false);
            }}
          />
        )}
      </button>
      {preview !== "failed" && (
        <label className="partial-import-review__selection">
          <input
            type="checkbox"
            aria-label={`Gesicht ${index + 1}`}
            disabled={preview !== "loaded"}
            checked={checked}
            onChange={(event) => onChecked(event.currentTarget.checked)}
          />
        </label>
      )}
      {preview === "failed" && (
        <button
          type="button"
          className="secondary-button"
          onClick={() => {
            setPreview("loading");
            setRetry((previous) => previous + 1);
          }}
        >
          Vorschau erneut laden
        </button>
      )}
    </div>
  );
}

export default function PartialImportReview({
  jobId,
  importLabel,
  complete,
  running,
  onComplete,
  onSaved,
}: {
  jobId: string;
  importLabel?: string;
  complete: boolean;
  running: boolean;
  onComplete: () => void;
  onSaved: (action: FaceHistoryAction) => void;
}) {
  const [page, setPage] = useState<ImportedPage>();
  const [request, setRequest] = useState<{ after?: string; previous?: ImportedPage }>({});
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [assigning, setAssigning] = useState<"selection" | ImportedFace>();
  const [original, setOriginal] = useState<ImportedFace>();
  const [photo, setPhoto] = useState<FaceImage>();
  const [originalError, setOriginalError] = useState("");
  const [originalNotice, setOriginalNotice] = useState("");
  const { index: personIndex, ready: peopleReady } = usePersonStore();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const savingNow = useRef(false);
  const region = useRef<HTMLElement>(null);
  const originalTrigger = useRef<HTMLButtonElement | null>(null);
  const endpoint = `${API_BASE}/imports/${encodeURIComponent(jobId)}/review/partial`;

  useEffect(() => {
    const controller = new AbortController();
    const query = request.after ? `?${new URLSearchParams({ after: request.after })}` : "";
    void requestJson<ImportedPage>(
      `${endpoint}${query}`,
      { signal: controller.signal },
      "Verarbeitete Gesichter konnten nicht geladen werden.",
    )
      .then((result) => {
        if (controller.signal.aborted) return;
        setSelected((previous) => {
          const revisions = new Map(
            request.previous?.items.map((face) => [face.id, face.revision]),
          );
          if (result.library_id !== request.previous?.library_id) return new Set();
          return new Set(
            result.items
              .filter((face) => previous.has(face.id) && revisions.get(face.id) === face.revision)
              .map((face) => face.id),
          );
        });
        setPage(result);
        setStale(false);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setError(failure instanceof Error ? failure.message : "Laden fehlgeschlagen.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [endpoint, request]);

  useEffect(() => {
    if (!original) return;
    const controller = new AbortController();
    void fetchImageDetail(original.image_id, controller.signal, { resolveGeometry: true })
      .then((detail) => {
        if (controller.signal.aborted) return;
        const library = getVerifiedWorkspaceLibraryId();
        if (
          (library && library !== page?.library_id) ||
          !detail.faces.some((face) => face.id === original.id)
        ) {
          setOriginalError("Dieses Gesicht ist nicht mehr verfügbar. Lade die Liste neu.");
          return;
        }
        setPhoto(detail);
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setOriginalError("Das Original konnte nicht geöffnet werden.");
      });
    return () => controller.abort();
  }, [original, page?.library_id]);

  const openOriginal = (face: ImportedFace, trigger: HTMLButtonElement) => {
    originalTrigger.current = trigger;
    setPhoto(undefined);
    setOriginalError("");
    setOriginalNotice("");
    setOriginal({ ...face });
  };
  const closeOriginal = () => {
    setPhoto(undefined);
    setOriginal(undefined);
    if (!originalTrigger.current?.isConnected)
      window.requestAnimationFrame(() => region.current?.focus({ preventScroll: true }));
  };

  const load = (after?: string) => {
    setError("");
    setLoading(true);
    setRequest({ after, previous: page });
  };

  const save = async (
    action: ImportAction,
    target?: { name: string; id: number | null },
    originalFace?: ImportedFace,
  ) => {
    if (
      !page ||
      loading ||
      stale ||
      savingNow.current ||
      (!originalFace && !selected.size) ||
      (action === "assign_person" && !target)
    )
      return;
    const subjects = originalFace
      ? page.items.filter(
          (face) => face.id === originalFace.id && face.revision === originalFace.revision,
        )
      : page.items.filter((face) => selected.has(face.id));
    if (!subjects.length) {
      const message =
        "Dieses Gesicht hat sich geändert. Lade die Liste neu, bevor du es bearbeitest.";
      if (originalFace && !target) setOriginalError(message);
      else setError(message);
      return;
    }
    const faces = subjects.map(({ id, revision }) => ({ id, revision }));
    savingNow.current = true;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const response = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          library_id: page.library_id,
          action,
          ...(target && { person_name: target.name, expected_target_person_id: target.id }),
          faces,
        }),
      });
      if (!response.ok) {
        if (response.status === 409) {
          setStale(true);
          if (!originalFace) setAssigning(undefined);
        }
        throw new Error(
          await readApiError(response, "Die Entscheidung konnte nicht gespeichert werden."),
        );
      }
      const { updated_count: count, history_action: historyAction } = (await response.json()) as {
        updated_count: number;
        history_action?: FaceHistoryAction;
      };
      setAssigning(undefined);
      setSelected((previous) => {
        const applied = new Set(faces.map((face) => face.id));
        return new Set([...previous].filter((id) => !applied.has(id)));
      });
      if (originalFace)
        setOriginalNotice(target ? `Gesicht „${target.name}“ zugeordnet.` : "Gesicht aussortiert.");
      if (historyAction) onSaved(historyAction);
      else
        setNotice(
          `${countWithLabel(count, "Gesicht", "Gesichter")} ${
            action === "assign_person"
              ? "zugeordnet"
              : action === "mark_unknown_person"
                ? "als unbekannte Person aussortiert"
                : "als Fehlerkennung aussortiert"
          }.`,
        );
      if (!originalFace) region.current?.focus({ preventScroll: true });
      load(request.after);
    } catch (failure: unknown) {
      const message = failure instanceof Error ? failure.message : "Speichern fehlgeschlagen.";
      if (originalFace && !target) setOriginalError(message);
      else setError(message);
    } finally {
      savingNow.current = false;
      setSaving(false);
    }
  };

  return (
    <section
      ref={region}
      tabIndex={-1}
      className="partial-import-review"
      aria-label="Verarbeitete Gesichter prüfen"
    >
      <header className="partial-import-review__tools">
        <span className="partial-import-review__scope" role="status">
          {importLabel && <strong>{importLabel} · </strong>}
          {selected.size
            ? `${selected.size.toLocaleString("de-DE")} ausgewählt`
            : `${complete || page?.review_ready ? "Import abgeschlossen" : running ? "Import läuft" : "Import angehalten"}${page?.items.length ? ` · ${countWithLabel(page.items.length, "Gesicht", "Gesichter")} zur Prüfung` : ""}`}
        </span>
        {selected.size > 0 && !stale ? (
          <>
            <button
              type="button"
              className="primary-button"
              disabled={saving || loading}
              onClick={() => {
                setError("");
                setAssigning("selection");
              }}
            >
              Person zuweisen
            </button>
            <ReviewActionPopover label="Aussortieren…">
              <button
                type="button"
                className="secondary-button"
                disabled={saving || loading}
                onClick={() => void save("mark_unknown_person")}
              >
                Als unbekannte Person aussortieren
              </button>
              <button
                type="button"
                className="secondary-button"
                disabled={saving || loading}
                onClick={() => void save("mark_not_face")}
              >
                Als Fehlerkennung aussortieren
              </button>
            </ReviewActionPopover>
            <button
              type="button"
              className="secondary-button"
              disabled={saving || loading}
              onClick={() => setSelected(new Set())}
            >
              Auswahl aufheben
            </button>
          </>
        ) : null}
        <button
          type="button"
          className="secondary-button"
          disabled={saving || loading}
          onClick={() => load()}
        >
          {stale ? "Geänderte Gesichter neu laden" : "Liste aktualisieren"}
        </button>
        {complete && selected.size === 0 && (
          <button type="button" className="secondary-button" disabled={saving} onClick={onComplete}>
            Gruppenprüfung öffnen
          </button>
        )}
      </header>
      {error && !assigning && <p role="alert">{error}</p>}
      {loading && !page && <p role="status">Gesichter werden geladen …</p>}
      {!loading && !error && !page?.items.length && (
        <p role="status">In diesem Ausschnitt sind keine offenen Gesichter.</p>
      )}
      {Boolean(page?.items.length) && (
        <fieldset
          className="partial-import-review__faces"
          aria-label="Gesichter zur Prüfung auswählen"
          disabled={saving || stale}
        >
          {page?.items.map((face, index) => (
            <ImportedFaceOption
              key={`${face.id}:${face.revision}`}
              face={face}
              index={index}
              checked={selected.has(face.id)}
              onView={(trigger) => openOriginal(face, trigger)}
              onChecked={(checked) => {
                setSelected((previous) => {
                  const next = new Set(previous);
                  if (checked) next.add(face.id);
                  else next.delete(face.id);
                  return next;
                });
              }}
            />
          ))}
        </fieldset>
      )}
      {originalError && !photo && <p role="alert">{originalError}</p>}
      {original && !photo && !originalError && <p role="status">Original wird geladen …</p>}
      {notice && <p role="status">{notice}</p>}
      {assigning && (
        <PersonAssignmentDialog
          overGallery={assigning !== "selection"}
          people={personIndex.persons}
          peopleStatus={peopleReady ? "ready" : "loading"}
          busy={saving}
          faceCount={stale ? 0 : assigning === "selection" ? selected.size : 1}
          wholeGroup={false}
          explicitScope
          scopeLabel={assigning !== "selection" ? "Markiertes Gesicht im Original" : undefined}
          error={error}
          onClose={() => setAssigning(undefined)}
          onRetry={() => void refreshPersons().catch(() => undefined)}
          onAssign={(name, id) =>
            void save(
              "assign_person",
              { name, id },
              assigning === "selection" ? undefined : assigning,
            )
          }
        />
      )}
      {photo && original && (
        <FullscreenImageGallery
          images={[photo]}
          activeIndex={0}
          onChange={() => undefined}
          onClose={closeOriginal}
          returnFocusRef={originalTrigger}
          onNavigateToCluster={(clusterId, _personName, groupKey) => {
            window.location.hash = navigationHash(
              groupKey
                ? { page: "review", groupKey, archiveClusterId: clusterId }
                : { page: "review", clusterId },
            );
            closeOriginal();
          }}
          sequence={{
            length: 1,
            activeIndex: 0,
            onChange: () => undefined,
            highlightedFaceId: original.id,
            onAssignFace:
              originalNotice || stale
                ? undefined
                : () => {
                    setError("");
                    setOriginalError("");
                    setAssigning(original);
                  },
            assignmentDialogOpen: Boolean(assigning && assigning !== "selection"),
            assignmentBusy: saving || loading,
            assignmentNotice: originalNotice,
            error: originalError || undefined,
            archiveBusy: saving || loading,
            onArchiveFace:
              originalNotice || stale
                ? undefined
                : (reason) => {
                    setOriginalError("");
                    void save(reason, undefined, original);
                  },
          }}
        />
      )}
      {page?.next_after && (
        <button
          type="button"
          className="secondary-button"
          disabled={loading || saving || selected.size > 0}
          onClick={() => load(page.next_after ?? undefined)}
        >
          Nächste Gesichter
        </button>
      )}
    </section>
  );
}
