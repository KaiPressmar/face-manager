import { useEffect, useRef, useState } from "react";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import { fetchPhotoWorkStatus, fetchSemanticSearchStatus, setPhotoWorkBoost, type PhotoWorkStatus } from "../visual-search/semanticSearchApi";
import { fetchVisualSearchStatus, type VisualSearchStatus } from "../visual-search/visualSearchApi";

function hasWork(status: VisualSearchStatus | undefined) {
  return Boolean(status?.enabled && !status.paused && (status.state === "pending" || status.state === "indexing"));
}

export default function PhotoIndexActivity() {
  const [work, setWork] = useState<PhotoWorkStatus>();
  const [status, setStatus] = useState<{ similar?: VisualSearchStatus; semantic?: VisualSearchStatus }>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const { values, loading, setPreference } = useUiPreferences();

  useEffect(() => {
    if (busy) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function read() {
      const [similar, semantic, activity] = await Promise.allSettled([
        fetchVisualSearchStatus(controller.signal),
        fetchSemanticSearchStatus(controller.signal),
        fetchPhotoWorkStatus(controller.signal),
      ]);
      if (controller.signal.aborted) return;
      setStatus((current) => ({
        similar: similar.status === "fulfilled" ? similar.value : current.similar,
        semantic: semantic.status === "fulfilled" ? semantic.value : current.semantic,
      }));
      if (activity.status === "fulfilled") setWork(activity.value);
      timer = window.setTimeout(() => void read(), 4000);
    }
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [busy]);

  const showIndexes = status.similar?.enabled || status.semantic?.enabled || work?.boosted;
  if (!work && !showIndexes) return null;
  const number = new Intl.NumberFormat("de-DE");
  const indexes = [["Bildähnlichkeit", status.similar], ["Inhaltssuche", status.semantic]] as const;
  const ready = hasWork(status.similar) || hasWork(status.semantic);
  const title = showIndexes ? "Fotoindizes" : "Hintergrundarbeit";
  return <section className="activity-center__section" aria-label={title}>
    <div className="activity-center__section-title">{title}</div>
    {indexes.map(([label, index]) => index?.enabled && <p key={label}>
        {label} · {number.format(index.indexed)} von {number.format(index.total)}
        {index.paused && " · pausiert"}
        {index.storage_limited && " · wartet auf freien Speicherplatz"}
      </p>)}
    <label>
      <input type="checkbox" checked={values.photo_work_idle_acceleration} disabled={loading}
        onChange={(event) => setPreference("photo_work_idle_acceleration", event.currentTarget.checked)} />
      Bei Inaktivität automatisch beschleunigen
    </label>
    {work?.automatic_boost && values.photo_work_idle_acceleration && ready &&
      <p role="status">{work.effective_workers === 0
        ? "Die automatische Beschleunigung wartet auf freien Arbeitsspeicher."
        : "Die Fotoindizes werden bei inaktiver App automatisch beschleunigt."}</p>}
    {work && (ready || work.boosted) && <div>
      {work.boosted && <p role="status">
        {work.admission_paused ? "Die Beschleunigung wartet auf andere Aktivitäten."
          : work.effective_workers === 0 ? "Die Beschleunigung wartet auf freien Arbeitsspeicher."
            : "Die Beschleunigung ist eingeschaltet."}
        {ready && work.active_workers !== undefined && work.effective_workers !== undefined &&
          ` ${number.format(work.active_workers)} Indexaufgaben laufen. Bis zu ${number.format(work.effective_workers)} können parallel laufen, wenn die App frei ist.`}
      </p>}
      <button type="button" className="secondary-button" aria-disabled={busy} aria-busy={busy} onClick={async () => {
        if (inFlight.current) return;
        inFlight.current = true;
        setBusy(true);
        setError("");
        try {
          setWork(await setPhotoWorkBoost(!work.boosted));
        } catch (failure) {
          setError(failure instanceof Error ? failure.message : "Die Beschleunigung konnte nicht geändert werden.");
        } finally {
          inFlight.current = false;
          setBusy(false);
        }
      }}>{work.boosted ? "Beschleunigung beenden" : "Fotoindizes vorübergehend beschleunigen"}</button>
    </div>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
