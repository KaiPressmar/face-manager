import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  API_BASE,
  apiFetch,
  faceCropUrl,
  readApiError,
  requestJson,
  type FaceHistoryAction,
} from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";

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
}: {
  face: ImportedFace;
  index: number;
  checked: boolean;
  onChecked: (checked: boolean) => void;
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
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const savingNow = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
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

  const load = (after?: string) => {
    setError("");
    setLoading(true);
    setRequest({ after, previous: page });
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!page || loading || stale || savingNow.current || !selected.size || !name.trim()) return;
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
          action: "assign_person",
          person_name: name.trim(),
          faces,
        }),
      });
      if (!response.ok) {
        setStale(response.status === 409);
        throw new Error(
          await readApiError(response, "Die Zuordnung konnte nicht gespeichert werden."),
        );
      }
      const { updated_count: count, history_action: historyAction } = (await response.json()) as {
        updated_count: number;
        history_action?: FaceHistoryAction;
      };
      setSelected(new Set());
      if (historyAction) onSaved(historyAction);
      else setNotice(`${countWithLabel(count, "Gesicht", "Gesichter")} zugeordnet.`);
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
            ? "Der Import läuft weiter. Du kannst bereits verarbeitete Gesichter zuordnen."
            : "Du kannst die bisher verarbeiteten Gesichter zuordnen."}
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
        <form onSubmit={(event) => void save(event)}>
          <fieldset disabled={saving || loading || stale}>
            <legend>Gesichter für eine Person auswählen</legend>
            <div className="partial-import-review__faces">
              {page?.items.map((face, index) => (
                <ImportedFaceOption
                  key={`${face.id}:${face.revision}`}
                  face={face}
                  index={index}
                  checked={selected.has(face.id)}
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
            <div className="partial-import-review__tools">
              <span>{selected.size} ausgewählt</span>
              <label>
                Person
                <input value={name} onChange={(event) => setName(event.currentTarget.value)} />
              </label>
              <button
                type="submit"
                className="primary-button"
                disabled={!selected.size || !name.trim()}
              >
                Person zuweisen
              </button>
            </div>
          </fieldset>
        </form>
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
