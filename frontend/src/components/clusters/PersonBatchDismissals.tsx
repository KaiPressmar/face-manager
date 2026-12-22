import { useState } from "react";
import { useApiResource } from "../../hooks/useApiResource";
import { faceCropUrl } from "../../utils/api";
import { countWithLabel } from "../../utils/germanFormatting";
import {
  fetchPersonBatchDismissals,
  restorePersonBatchDismissals,
} from "../../utils/personBatchApi";

const PAGE = 48;
/** Events after which the list of declined faces may have changed. */
const CHANGING_REASONS = new Set([
  "dismiss_person_batch_suggestions",
  "restore_person_batch_dismissals",
]);

/**
 * Faces declined for this person with „Nicht diese Person“ in „Pro Person“. The decision is permanent
 * and not in the change history, so it can be reviewed and taken back here.
 */
export default function PersonBatchDismissals({
  personId,
  personLabel,
}: {
  personId: number;
  personLabel: string;
}) {
  const [limit, setLimit] = useState(PAGE);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error?: boolean }>();
  const resource = useApiResource(
    `person-batch-dismissals:${personId}:${limit}`,
    (signal) => fetchPersonBatchDismissals(personId, { limit }, signal),
    {
      topics: ["clusters"],
      shouldReload: (_topic, event: { reason?: string } | undefined) =>
        event?.reason === "database_import" ? "reset" : CHANGING_REASONS.has(event?.reason ?? ""),
    },
  );
  const data = resource.data;
  if (!data || data.person_id !== personId || (data.total === 0 && !message)) return null;

  const restore = async (faceIds: number[]) => {
    if (busy || !faceIds.length) return;
    setBusy(true);
    setMessage(undefined);
    try {
      const restored = await restorePersonBatchDismissals(personId, faceIds);
      setMessage({
        text:
          restored === 1
            ? `1 Gesicht wird „${personLabel}“ wieder vorgeschlagen, sobald die nächste Prüfung gelaufen ist.`
            : `${restored.toLocaleString("de-DE")} Gesichter werden „${personLabel}“ wieder vorgeschlagen, sobald die nächste Prüfung gelaufen ist.`,
      });
      resource.reload();
    } catch (error) {
      setMessage({
        text:
          error instanceof Error
            ? error.message
            : "Die Gesichter konnten nicht wieder vorgeschlagen werden.",
        error: true,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <details className="person-dismissals">
      <summary>
        Abgelehnte Vorschläge{data.total > 0 && ` (${data.total.toLocaleString("de-DE")})`}
      </summary>
      <p>
        Diese Gesichter hast du in „Pro Person“ mit „Nicht diese Person“ abgelehnt. Sie werden „
        {personLabel}“ nicht mehr vorgeschlagen. Das gilt dauerhaft und steht nicht im
        Änderungsverlauf; hier kannst du es aufheben.
      </p>
      {message && <p role={message.error ? "alert" : "status"}>{message.text}</p>}
      {data.items.length > 0 && (
        <>
          <ul className="person-dismissals__list" aria-label="Abgelehnte Gesichter">
            {data.items.map((item, index) => (
              <li key={item.face_id}>
                <img
                  src={faceCropUrl(item.face_id)}
                  alt=""
                  loading="lazy"
                  width={72}
                  height={72}
                  onError={(event) => {
                    event.currentTarget.style.visibility = "hidden";
                  }}
                />
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy}
                  aria-label={`Gesicht ${index + 1} wieder vorschlagen`}
                  onClick={() => void restore([item.face_id])}
                >
                  Wieder vorschlagen
                </button>
              </li>
            ))}
          </ul>
          <div className="person-dismissals__actions">
            {data.items.length < data.total && (
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={() => setLimit((value) => value + PAGE)}
              >
                Weitere{" "}
                {countWithLabel(
                  Math.min(PAGE, data.total - data.items.length),
                  "Gesicht",
                  "Gesichter",
                )}{" "}
                zeigen
              </button>
            )}
            <button
              type="button"
              className="secondary-button"
              disabled={busy || data.items.length < data.total}
              title={
                data.items.length < data.total
                  ? "Zeige zuerst alle Gesichter, um alle auf einmal aufzuheben."
                  : undefined
              }
              onClick={() => void restore(data.items.map((item) => item.face_id))}
            >
              Alle {countWithLabel(data.total, "Gesicht", "Gesichter")} wieder vorschlagen
            </button>
          </div>
        </>
      )}
    </details>
  );
}
