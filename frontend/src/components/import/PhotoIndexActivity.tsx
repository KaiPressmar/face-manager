import { useEffect, useRef, useState } from "react";
import { useSemanticSearchStatus } from "../visual-search/useSemanticSearchStatus";
import { useUiPreferences } from "../../hooks/useUiPreferences";
import {
  fetchPhotoWorkStatus,
  setPhotoWorkBoost,
  type PhotoWorkStatus,
} from "../visual-search/semanticSearchApi";
import {
  photoIndexBlockedReasonLabel,
  photoIndexPhaseLabel,
  type VisualSearchStatus,
} from "../visual-search/visualSearchApi";

import { useVisualIndexStatus } from "../visual-search/VisualIndexStatus";
import { ActivityProgress } from "./ActivityProgress";
import ActionPopover from "../shared/ActionPopover";

const number = new Intl.NumberFormat("de-DE");
const timestamp = new Intl.DateTimeFormat("de-DE", { dateStyle: "short", timeStyle: "medium" });
const activePhases = new Set(["reconciling", "preparing", "indexing", "fingerprints"]);

type IndexActivityState = "running" | "waiting" | "paused";

function indexBlocker(index: VisualSearchStatus) {
  if (index.paused || index.state === "paused") return undefined;
  return photoIndexBlockedReasonLabel(index.storage_limited ? "storage" : index.blocked_reason);
}

function indexActivityState(index: VisualSearchStatus | undefined): IndexActivityState | undefined {
  if (!index?.enabled || index.state === "disabled" || index.state === "unavailable")
    return undefined;
  if (index.paused || index.state === "paused") return "paused";
  if (index.phase === "ready") return undefined;
  if (index.phase === "waiting" || indexBlocker(index)) return "waiting";
  if (activePhases.has(index.phase ?? "") || index.state === "indexing") return "running";
  return index.state === "pending" ? "waiting" : undefined;
}

interface PhotoIndexEntry {
  label: string;
  index: VisualSearchStatus;
  state?: IndexActivityState;
  stale: boolean;
}

export function usePhotoIndexActivities(open: boolean) {
  const { status: similar, error: similarError } = useVisualIndexStatus(open);
  const { status: semantic, error: semanticError } = useSemanticSearchStatus(open);
  const indexes: PhotoIndexEntry[] = [];
  if (similar?.enabled)
    indexes.push({
      label: "Bildähnlichkeit",
      index: similar,
      state: indexActivityState(similar),
      stale: Boolean(similarError),
    });
  if (semantic?.enabled)
    indexes.push({
      label: "Inhaltssuche",
      index: semantic,
      state: semantic.model_operation ? undefined : indexActivityState(semantic),
      stale: Boolean(semanticError),
    });
  return indexes;
}

function waitingDuration(seconds: number | null | undefined) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 1) return undefined;
  const whole = Math.floor(seconds);
  if (whole < 60) return `${number.format(whole)} Sek.`;
  if (whole < 3600) return `${number.format(Math.floor(whole / 60))} Min.`;
  return `${number.format(Math.floor(whole / 3600))} Std. ${number.format(Math.floor(whole / 60) % 60)} Min.`;
}

function IndexProgress({ label, index, state, stale }: PhotoIndexEntry) {
  const phase =
    (state === "waiting"
      ? "Wartet"
      : state === "paused"
        ? "Pausiert"
        : photoIndexPhaseLabel(index)) ?? (state === "running" ? "Bereitet Fotos vor" : undefined);
  const blocker = indexBlocker(index);
  const waited = !stale && state === "waiting" ? waitingDuration(index.waiting_seconds) : undefined;
  const committed =
    typeof index.last_commit_at === "number" ? new Date(index.last_commit_at * 1000) : undefined;
  const commitTime = committed && Number.isFinite(committed.getTime()) ? committed : undefined;
  return (
    <li
      className={`photo-index-activity__item${state === "waiting" || state === "paused" ? " photo-index-activity__item--waiting" : ""}`}
    >
      <p>
        <strong>{label}</strong> · {number.format(index.indexed)} von {number.format(index.total)}
        {phase && ` · ${phase}`}
      </p>
      {!stale && state && index.total > 0 && (
        <ActivityProgress value={(index.indexed / index.total) * 100} label={label} />
      )}
      {blocker && <p>{blocker}</p>}
      {stale && <p>Letzter bekannter Stand.</p>}
      {(waited || commitTime || index.unavailable > 0) && (
        <dl className="photo-index-activity__details">
          {waited && (
            <>
              <dt>Wartezeit</dt>
              <dd>{waited}</dd>
            </>
          )}
          {commitTime && (
            <>
              <dt>Letzter Fortschritt</dt>
              <dd>
                <time dateTime={commitTime.toISOString()}>{timestamp.format(commitTime)}</time>
              </dd>
            </>
          )}
          {index.unavailable > 0 && (
            <>
              <dt>Nicht verfügbar</dt>
              <dd>{number.format(index.unavailable)}</dd>
            </>
          )}
        </dl>
      )}
    </li>
  );
}

export default function PhotoIndexActivity({ indexes }: { indexes: PhotoIndexEntry[] }) {
  const [work, setWork] = useState<PhotoWorkStatus>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const { values, loading, setPreference } = useUiPreferences();

  useEffect(() => {
    if (busy) return;
    const controller = new AbortController();
    let timer: number | undefined;
    let reading = false;
    async function read() {
      window.clearTimeout(timer);
      if (document.hidden || reading) return;
      reading = true;
      try {
        const activity = await fetchPhotoWorkStatus(controller.signal);
        if (!controller.signal.aborted) setWork(activity);
      } catch {
        /* Retain the last known acceleration settings. */
      } finally {
        reading = false;
        if (!controller.signal.aborted && !document.hidden)
          timer = window.setTimeout(() => void read(), 4000);
      }
    }
    document.addEventListener("visibilitychange", read);
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", read);
    };
  }, [busy]);

  const activeIndexes = indexes.filter(({ state, stale }) => state || stale);
  const idleIndexes = indexes.filter(({ state, stale }) => !state && !stale);
  const showIndexes = activeIndexes.length > 0 || work?.boosted;
  if (!work && !showIndexes) return null;
  const pending = indexes.some(
    ({ index, state, stale }) =>
      !stale &&
      state !== "paused" &&
      (index.state === "pending" || index.state === "indexing" || index.phase === "fingerprints"),
  );
  const title = showIndexes ? "Fotoindizes" : "Hintergrundarbeit";
  const sharedBlocker = photoIndexBlockedReasonLabel(work?.index_blocked_reason);
  const modeHints = {
    import: "Während des Imports nutzen Fotoindizes nur einen Teil der freien Rechenkapazität.",
    foreground: "Angeforderte Fotos und Ansichten haben Vorrang.",
    idle: undefined,
  };
  const sharedHint = sharedBlocker ?? modeHints[work?.index_mode ?? "idle"];
  const showSharedHint =
    sharedHint && !indexes.some(({ index }) => indexBlocker(index) === sharedHint);
  const laneLimit =
    work?.index_lane_limit === undefined
      ? work?.effective_workers
      : Math.min(work.index_lane_limit, work.effective_workers ?? work.index_lane_limit);
  const activeWorkers = work?.active_workers;
  const toggleBoost = async () => {
    if (!work || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      setWork(await setPhotoWorkBoost(!work.boosted));
    } catch (failure) {
      setError(
        failure instanceof Error
          ? failure.message
          : "Die Beschleunigung konnte nicht geändert werden.",
      );
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };
  return (
    <section className="activity-center__section photo-index-activity" aria-label={title}>
      <header className="photo-index-activity__heading">
        {showIndexes && <h3 className="activity-center__section-title">{title}</h3>}
        <ActionPopover label="Hintergrundoptionen" closeOnAction={false}>
          <div className="photo-index-activity__options">
            <label>
              <input
                type="checkbox"
                checked={values.photo_work_idle_acceleration}
                disabled={loading}
                onChange={(event) =>
                  setPreference("photo_work_idle_acceleration", event.currentTarget.checked)
                }
              />
              Bei Inaktivität automatisch beschleunigen
            </label>
            {pending && activeWorkers !== undefined && laneLimit !== undefined && (
              <p>
                Indexaufgaben · {number.format(activeWorkers)} aktiv · {number.format(laneLimit)}{" "}
                gleichzeitig möglich
              </p>
            )}
            {idleIndexes.length > 0 && (
              <ul className="photo-index-activity__list">
                {idleIndexes.map((entry) => (
                  <IndexProgress key={entry.label} {...entry} />
                ))}
              </ul>
            )}
            {work && (pending || work.boosted) && (
              <button
                type="button"
                className="secondary-button"
                aria-disabled={busy}
                aria-busy={busy}
                onClick={() => void toggleBoost()}
              >
                {work.boosted
                  ? "Beschleunigung beenden"
                  : "Fotoindizes vorübergehend beschleunigen"}
              </button>
            )}
            {error && <p role="alert">{error}</p>}
          </div>
        </ActionPopover>
      </header>
      {activeIndexes.length > 0 && (
        <ul className="photo-index-activity__list">
          {activeIndexes.map((entry) => (
            <IndexProgress key={entry.label} {...entry} />
          ))}
        </ul>
      )}
      {pending && showSharedHint && <p>{sharedHint}</p>}
      {work?.automatic_boost && values.photo_work_idle_acceleration && pending && (
        <p role="status">
          {work.effective_workers === 0
            ? "Die automatische Beschleunigung wartet auf freien Arbeitsspeicher."
            : "Die Fotoindizes werden bei inaktiver App automatisch beschleunigt."}
        </p>
      )}
      {work?.boosted && (
        <p role="status">
          {work.admission_paused
            ? "Die Beschleunigung wartet auf andere Aktivitäten."
            : work.effective_workers === 0
              ? "Die Beschleunigung wartet auf freien Arbeitsspeicher."
              : "Die Beschleunigung ist eingeschaltet."}
        </p>
      )}
    </section>
  );
}
