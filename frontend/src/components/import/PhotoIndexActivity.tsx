import { useEffect, useRef, useState } from "react";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import { fetchPhotoWorkStatus, fetchSemanticSearchStatus, setPhotoWorkBoost, type PhotoWorkStatus } from "../visual-search/semanticSearchApi";
import {
  fetchVisualSearchStatus, photoIndexBlockedReasonLabel, photoIndexPhaseLabel, type VisualSearchStatus,
} from "../visual-search/visualSearchApi";

const number = new Intl.NumberFormat("de-DE");
const timestamp = new Intl.DateTimeFormat("de-DE", { dateStyle: "short", timeStyle: "medium" });

function waitingDuration(seconds: number | null | undefined) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 1) return undefined;
  const whole = Math.floor(seconds);
  if (whole < 60) return `${number.format(whole)} Sek.`;
  if (whole < 3600) return `${number.format(Math.floor(whole / 60))} Min.`;
  return `${number.format(Math.floor(whole / 3600))} Std. ${number.format(Math.floor(whole / 60) % 60)} Min.`;
}

function IndexProgress({ label, index }: { label: string; index: VisualSearchStatus }) {
  const phase = photoIndexPhaseLabel(index);
  const blocker = !index.paused && (index.storage_limited
    ? photoIndexBlockedReasonLabel("storage") : photoIndexBlockedReasonLabel(index.blocked_reason));
  const waited = !index.paused && (blocker || index.phase === "waiting") ? waitingDuration(index.waiting_seconds) : undefined;
  const committed = typeof index.last_commit_at === "number" ? new Date(index.last_commit_at * 1000) : undefined;
  const commitTime = committed && Number.isFinite(committed.getTime()) ? committed : undefined;
  return <li className="photo-index-activity__item">
    <p><strong>{label}</strong> · {number.format(index.indexed)} von {number.format(index.total)}
      {phase && ` · ${phase}`}
    </p>
    {blocker && <p>{blocker}</p>}
    {(waited || commitTime || index.unavailable > 0) && <dl className="photo-index-activity__details">
      {waited && <><dt>Wartezeit</dt><dd>{waited}</dd></>}
      {commitTime && <><dt>Letzter Fortschritt</dt><dd>
        <time dateTime={commitTime.toISOString()}>{timestamp.format(commitTime)}</time>
      </dd></>}
      {index.unavailable > 0 && <><dt>Nicht verfügbar</dt><dd>{number.format(index.unavailable)}</dd></>}
    </dl>}
  </li>;
}

function hasWork(status: VisualSearchStatus | undefined) {
  return Boolean(status?.enabled && !status.paused &&
    (status.state === "pending" || status.state === "indexing" || status.phase === "fingerprints"));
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
  const indexes = [["Bildähnlichkeit", status.similar], ["Inhaltssuche", status.semantic]] as const;
  const pending = hasWork(status.similar) || hasWork(status.semantic);
  const title = showIndexes ? "Fotoindizes" : "Hintergrundarbeit";
  const sharedBlocker = photoIndexBlockedReasonLabel(work?.index_blocked_reason);
  const modeHints = {
    import: "Während des Imports nutzen Fotoindizes nur einen Teil der freien Rechenkapazität.",
    foreground: "Angeforderte Fotos und Ansichten haben Vorrang.",
    idle: undefined,
  };
  const sharedHint = sharedBlocker ?? modeHints[work?.index_mode ?? "idle"];
  const showSharedHint = sharedHint && !indexes.some(([, index]) =>
    index?.enabled && !index.paused && photoIndexBlockedReasonLabel(index.blocked_reason) === sharedHint);
  const laneLimit = work?.index_lane_limit === undefined ? work?.effective_workers
    : Math.min(work.index_lane_limit, work.effective_workers ?? work.index_lane_limit);
  const activeWorkers = work?.active_workers;
  return <section className="activity-center__section photo-index-activity" aria-label={title}>
    <div className="activity-center__section-title">{title}</div>
    {indexes.some(([, index]) => index?.enabled) && <ul className="photo-index-activity__list">
      {indexes.map(([label, index]) => index?.enabled && <IndexProgress key={label} label={label} index={index} />)}
    </ul>}
    {pending && showSharedHint && <p>{sharedHint}</p>}
    {pending && activeWorkers !== undefined && laneLimit !== undefined &&
      <p>Indexaufgaben · {number.format(activeWorkers)} aktiv · {number.format(laneLimit)} gleichzeitig möglich</p>}
    <label>
      <input type="checkbox" checked={values.photo_work_idle_acceleration} disabled={loading}
        onChange={(event) => setPreference("photo_work_idle_acceleration", event.currentTarget.checked)} />
      Bei Inaktivität automatisch beschleunigen
    </label>
    {work?.automatic_boost && values.photo_work_idle_acceleration && pending &&
      <p role="status">{work.effective_workers === 0
        ? "Die automatische Beschleunigung wartet auf freien Arbeitsspeicher."
        : "Die Fotoindizes werden bei inaktiver App automatisch beschleunigt."}</p>}
    {work && (pending || work.boosted) && <div>
      {work.boosted && <p role="status">
        {work.admission_paused ? "Die Beschleunigung wartet auf andere Aktivitäten."
          : work.effective_workers === 0 ? "Die Beschleunigung wartet auf freien Arbeitsspeicher."
            : "Die Beschleunigung ist eingeschaltet."}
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
