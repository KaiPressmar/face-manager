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
import { resolveAssignmentTarget } from "../../utils/personNameCore";
import { usePersonStore } from "../../utils/personNames";
import FullscreenImageGallery from "../people/FullscreenImageGallery";
import PersonCombobox, { type PersonOption } from "./PersonCombobox";

type ImportAction = "assign_person" | "mark_unknown_person";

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
      <label>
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
        <input
          type="checkbox"
          disabled={preview !== "loaded"}
          checked={checked}
          onChange={(event) => onChecked(event.currentTarget.checked)}
        />{" "}
        Gesicht {index + 1}
      </label>
      {preview === "loaded" && (
        <button
          type="button"
          className="secondary-button"
          onClick={(event) => onView(event.currentTarget)}
          aria-label={`Original zu Gesicht ${index + 1} ansehen`}
        >
          Original ansehen
        </button>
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
  complete,
  running,
  onComplete,
  onSaved,
}: {
  jobId: string;
  complete: boolean;
  running: boolean;
  onComplete: () => void;
  onSaved: (action: FaceHistoryAction) => void;
}) {
  const [page, setPage] = useState<ImportedPage>();
  const [request, setRequest] = useState<{ after?: string; previous?: ImportedPage }>({});
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [name, setName] = useState("");
  const [pickedPerson, setPickedPerson] = useState<PersonOption>();
  const [original, setOriginal] = useState<ImportedFace>();
  const [photo, setPhoto] = useState<FaceImage>();
  const [originalError, setOriginalError] = useState("");
  const { index: personIndex, ready: peopleReady } = usePersonStore();
  const { exact, candidates } = resolveAssignmentTarget(personIndex.persons, name.trim());
  const targetPerson = pickedPerson ?? exact;
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const savingNow = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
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
    setOriginal({ ...face });
  };
  const closeOriginal = () => {
    setPhoto(undefined);
    setOriginal(undefined);
  };

  const load = (after?: string) => {
    setError("");
    setLoading(true);
    setRequest({ after, previous: page });
  };

  const save = async (action: ImportAction, target?: { name: string; id: number | null }) => {
    if (
      !page ||
      loading ||
      stale ||
      savingNow.current ||
      !selected.size ||
      (action === "assign_person" && !target)
    )
      return;
    const faces = page.items
      .filter((face) => selected.has(face.id))
      .map(({ id, revision }) => ({ id, revision }));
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
          setName("");
          setPickedPerson(undefined);
        }
        throw new Error(
          await readApiError(response, "Die Entscheidung konnte nicht gespeichert werden."),
        );
      }
      const { updated_count: count, history_action: historyAction } = (await response.json()) as {
        updated_count: number;
        history_action?: FaceHistoryAction;
      };
      setSelected(new Set());
      if (historyAction) onSaved(historyAction);
      else
        setNotice(
          `${countWithLabel(count, "Gesicht", "Gesichter")} ${action === "assign_person" ? "zugeordnet" : "als unbekannte Person aussortiert"}.`,
        );
      heading.current?.focus({ preventScroll: true });
      load(request.after);
    } catch (failure: unknown) {
      setError(failure instanceof Error ? failure.message : "Speichern fehlgeschlagen.");
    } finally {
      savingNow.current = false;
      setSaving(false);
    }
  };

  return (
    <section className="partial-import-review" aria-label="Verarbeitete Gesichter prüfen">
      <h2 ref={heading} tabIndex={-1}>
        Verarbeitete Gesichter prüfen
      </h2>
      <p>
        {complete || page?.review_ready
          ? "Der Import ist abgeschlossen. Du kannst diese Auswahl fertig bearbeiten."
          : running
            ? "Der Import läuft weiter. Du kannst bereits verarbeitete Gesichter prüfen."
            : "Du kannst die bisher verarbeiteten Gesichter prüfen."}
      </p>
      {error && <p role="alert">{error}</p>}
      <p role="status">
        {notice ||
          (loading
            ? "Gesichter werden geladen …"
            : !error && !page?.items.length
              ? "In diesem Ausschnitt sind keine offenen Gesichter."
              : "")}
      </p>
      <div className="partial-import-review__tools">
        <button
          type="button"
          className="secondary-button"
          disabled={saving || loading}
          onClick={() => load()}
        >
          {stale ? "Geänderte Gesichter neu laden" : "Liste aktualisieren"}
        </button>
        {complete && (
          <button
            type="button"
            className="secondary-button"
            disabled={saving || selected.size > 0}
            onClick={onComplete}
          >
            Gruppenprüfung öffnen
          </button>
        )}
      </div>
      {Boolean(page?.items.length) && (
        <form onSubmit={(event) => event.preventDefault()}>
          <fieldset disabled={saving || loading || stale}>
            <legend>Gesichter zur Prüfung auswählen</legend>
            <div className="partial-import-review__faces">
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
            </div>
            {originalError && <p role="alert">{originalError}</p>}
            {original && !photo && !originalError && <p role="status">Original wird geladen …</p>}
            {selected.size > 0 && (
              <div className="partial-import-review__tools">
                <span>{countWithLabel(selected.size, "Gesicht", "Gesichter")} ausgewählt</span>
                <PersonCombobox
                  people={personIndex.persons}
                  label="Person suchen"
                  placeholder="Person suchen oder neuen Namen eingeben"
                  value={name}
                  onChange={(value) => {
                    setPickedPerson(undefined);
                    setName(value);
                  }}
                  onSelect={(person) => {
                    setPickedPerson(person);
                    setName(person.name);
                  }}
                  onConfirm={
                    targetPerson && peopleReady
                      ? () => void save("assign_person", targetPerson)
                      : undefined
                  }
                />
                <button
                  type="button"
                  className="primary-button"
                  disabled={
                    !peopleReady || (!targetPerson && (!name.trim() || Boolean(candidates.length)))
                  }
                  onClick={() =>
                    void save("assign_person", targetPerson ?? { name: name.trim(), id: null })
                  }
                >
                  {targetPerson
                    ? "Person zuweisen"
                    : name.trim() && !candidates.length
                      ? "Neue Person anlegen und zuweisen"
                      : "Person zuweisen"}
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => void save("mark_unknown_person")}
                >
                  Auswahl als unbekannte Person aussortieren
                </button>
              </div>
            )}
          </fieldset>
        </form>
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
