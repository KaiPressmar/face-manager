import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  apiFetch,
  fetchImageMotionDetails,
  imageFileUrl,
  imageFrameUrl,
  type ImageMotionDetails,
} from "../../utils/api";
import { Icon } from "../shared/Icon";
import { downloadFile, pngBase64, type NativeSaveResult } from "../../utils/fileExport";
import "./GalleryMotion.css";

export function formatMediaTime(milliseconds: number) {
  const total = Math.floor(Math.max(0, milliseconds) / 1000);
  const seconds = String(total % 60).padStart(2, "0");
  if (total < 3600) return `${Math.floor(total / 60)}:${seconds}`;
  return `${Math.floor(total / 3600)}:${String(Math.floor(total / 60) % 60).padStart(2, "0")}:${seconds}`;
}

interface GalleryMotionProps {
  id: number;
  filename: string;
  gif: boolean;
  durationMs?: number | null;
  initialDetails?: ImageMotionDetails;
  startTimeMs: number;
  width: number;
  height: number;
  poster: string;
  suspended: boolean;
  faces: { id: number; timeMs: number; label: string }[];
  onFrame: (frame: { timeMs: number; width: number; height: number } | null) => void;
  onMessage: (message: string) => void;
  onOpenLocation: () => void;
  children: ReactNode;
}

function gifPosition(milliseconds: number, duration: number, loopCount?: number | null) {
  if (duration <= 0) return 0;
  const elapsed = Math.max(0, Math.floor(milliseconds));
  if (loopCount !== 0 && elapsed >= duration * ((loopCount ?? 0) + 1)) return duration - 1;
  return elapsed % duration;
}

type Desktop = Window & {
  pywebview?: {
    api?: { save_motion_png?: (name: string, data: string) => Promise<NativeSaveResult> };
  };
};

async function saveFrame(blob: Blob, filename: string, timeMs: number) {
  const name = `${filename.replace(/\.[^.]+$/, "")}-${formatMediaTime(timeMs).replace(/:/g, "-")}.${String(timeMs % 1000).padStart(3, "0")}.png`;
  const desktop = (window as Desktop).pywebview?.api;
  if (desktop?.save_motion_png) {
    const result = await desktop.save_motion_png(name, await pngBase64(blob));
    if (result.status === "error")
      throw new Error(result.message || "Das Einzelbild konnte nicht gespeichert werden.");
    return result.status === "saved" ? "Einzelbild gespeichert." : undefined;
  }
  downloadFile(blob, name);
  return "PNG-Download wurde gestartet.";
}

function videoFramePng(video: HTMLVideoElement): Promise<Blob> {
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  const context = canvas.getContext("2d");
  if (!context) return Promise.reject(new Error("Das Einzelbild konnte nicht gelesen werden."));
  context.drawImage(video, 0, 0);
  return new Promise((resolve, reject) =>
    canvas.toBlob(
      (blob) =>
        blob ? resolve(blob) : reject(new Error("Das Einzelbild konnte nicht erstellt werden.")),
      "image/png",
    ),
  );
}

export default function GalleryMotion({
  id,
  filename,
  gif,
  durationMs,
  initialDetails,
  startTimeMs,
  width,
  height,
  poster,
  suspended,
  faces,
  onFrame,
  onMessage,
  onOpenLocation,
  children,
}: GalleryMotionProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const stillImage = useRef<HTMLImageElement>(null);
  const presentedTime = useRef<number>();
  const imageArea = useRef<HTMLDivElement>(null);
  const gifStarted = useRef<number>();
  const [gifPlayback, setGifPlayback] = useState(0);
  const [dimensions, setDimensions] = useState({ width, height });
  const [area, setArea] = useState({ width: 0, height: 0 });
  const [details, setDetails] = useState(initialDetails);
  const [duration, setDuration] = useState(durationMs ?? 0);
  const [time, setTime] = useState(startTimeMs);
  const [stillFrameTime, setStillFrameTime] = useState(startTimeMs);
  const [ready, setReady] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [retry, setRetry] = useState(0);
  const [error, setError] = useState(false);
  const [frameError, setFrameError] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [stepping, setStepping] = useState(false);
  const busy = useRef(false);
  const total = details?.duration_ms ?? duration;
  const serverFrames = !gif && error && total > 0;
  const useStill = gif || serverFrames;

  useEffect(() => {
    if (initialDetails && !retry) return;
    const controller = new AbortController();
    void fetchImageMotionDetails(id, controller.signal)
      .then(setDetails)
      .catch(() => undefined);
    return () => controller.abort();
  }, [id, initialDetails, retry]);

  useEffect(() => {
    const element = imageArea.current;
    const observer = new ResizeObserver(([entry]) => {
      setArea({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    if (element) observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!suspended) return;
    videoRef.current?.pause();
    if (gif && playing) {
      const length = details?.duration_ms ?? duration;
      if (gifStarted.current !== undefined)
        setTime(gifPosition(performance.now() - gifStarted.current, length, details?.loop_count));
      setPlaying(false);
    }
  }, [details?.duration_ms, details?.loop_count, duration, gif, playing, suspended]);
  useEffect(() => {
    if (!useStill || playing) return;
    const timer = window.setTimeout(() => setStillFrameTime(time), 90);
    return () => window.clearTimeout(timer);
  }, [useStill, playing, time]);
  useEffect(() => {
    if (!gif || !playing || !ready || !details || !total || details.loop_count === 0) return;
    const started = gifStarted.current;
    if (started === undefined) return;
    const playbackMs = total * ((details.loop_count ?? 0) + 1);
    const timer = window.setTimeout(
      () => {
        setTime(total - 1);
        setReady(false);
        setPlaying(false);
      },
      Math.max(0, playbackMs - (performance.now() - started)),
    );
    return () => window.clearTimeout(timer);
  }, [details, gif, playing, ready, total]);

  const original = imageFileUrl(id, retry || undefined);
  const lastFrameTime = Math.max(0, total - 1);
  const gifAnimated = gif && details?.media_type !== "photo" && details?.frame_count !== 1;
  const scale =
    dimensions.width > 0 && dimensions.height > 0
      ? Math.min(area.width / dimensions.width, area.height / dimensions.height)
      : 0;
  const frameSrc =
    gif && playing
      ? imageFileUrl(id, gifPlayback)
      : useStill && stillFrameTime > 0
        ? imageFrameUrl(id, stillFrameTime)
        : poster;
  const canExtract =
    ready &&
    !playing &&
    (!error || serverFrames) &&
    !frameError &&
    !suspended &&
    !stepping &&
    (!useStill || stillFrameTime === time);

  // The playhead can be between presentation timestamps, especially after a
  // manual seek. Only match faces against the frame actually sent for display.
  useEffect(() => {
    const video = videoRef.current;
    if (!video?.requestVideoFrameCallback || !faces.length) return;
    let callback: number;
    const presented: VideoFrameRequestCallback = (_, metadata) => {
      if (!video.seeking) {
        const timeMs = Math.round(metadata.mediaTime * 1000);
        presentedTime.current = timeMs;
        if (video.paused) onFrame({ timeMs, width: video.videoWidth, height: video.videoHeight });
      }
      callback = video.requestVideoFrameCallback(presented);
    };
    callback = video.requestVideoFrameCallback(presented);
    return () => {
      video.cancelVideoFrameCallback(callback);
      presentedTime.current = undefined;
    };
  }, [original, error, faces.length, onFrame]);

  const reportStill = (image: HTMLImageElement, position: number) => {
    const starts = gif && details?.frame_times_ms;
    const next = starts ? starts.findIndex((start) => start > position) : -1;
    const timeMs =
      starts && starts.length ? starts[(next < 0 ? starts.length : next) - 1] : position;
    onFrame({ timeMs, width: image.naturalWidth, height: image.naturalHeight });
  };

  const handlePausedVideo = (video: HTMLVideoElement) => {
    if (!video.paused || video.seeking || video.readyState < 2) {
      onFrame(null);
      return;
    }
    const position = Math.round(video.currentTime * 1000);
    setReady(true);
    setTime(position);
    onFrame({
      timeMs: presentedTime.current ?? position,
      width: video.videoWidth,
      height: video.videoHeight,
    });
  };

  const seek = (position: number) => {
    const target = Math.round(Math.max(0, Math.min(lastFrameTime, position)));
    if (useStill) {
      setPlaying(false);
      setFrameError(false);
      // Sliding back before the debounce expires keeps the same <img>. It
      // won't emit another load event, so reuse its verified dimensions.
      const image = stillImage.current;
      if (!playing && target === stillFrameTime && image?.complete && image.naturalWidth) {
        setReady(true);
        reportStill(image, target);
      } else {
        setReady(false);
        onFrame(null);
      }
      setTime(target);
    } else if (videoRef.current) {
      const video = videoRef.current;
      video.pause();
      video.currentTime = target / 1000;
      if (!video.seeking) handlePausedVideo(video);
    }
  };

  const step = async (direction: -1 | 1) => {
    if (!canExtract || busy.current) return;
    const frameTimes = details?.frame_times_ms;
    if (gif && frameTimes?.length) {
      const currentIndex = frameTimes.findIndex((position) => position > time);
      const index = currentIndex < 0 ? frameTimes.length - 1 : currentIndex - 1;
      const target = frameTimes[index + direction];
      if (target !== undefined) seek(target);
      return;
    }
    if (!gif && details?.fps) {
      busy.current = true;
      setStepping(true);
      try {
        const response = await apiFetch(imageFrameUrl(id, time, direction));
        if (!response.ok) throw new Error("Die Einzelbildposition konnte nicht geladen werden.");
        const position = response.headers.get("X-Frame-Time-Ms");
        await response.body?.cancel();
        if (position === null || !Number.isFinite(Number(position)))
          throw new Error("Die Einzelbildposition konnte nicht bestimmt werden.");
        seek(Number(position));
      } catch (problem) {
        onMessage(
          problem instanceof Error
            ? problem.message
            : "Das Einzelbild konnte nicht geladen werden.",
        );
      } finally {
        busy.current = false;
        setStepping(false);
      }
    }
  };

  const getFrame = () => {
    const video = videoRef.current;
    if (video && !video.seeking && video.paused) return videoFramePng(video);
    return apiFetch(imageFrameUrl(id, time)).then((response) => {
      if (!response.ok) throw new Error("Das Einzelbild konnte nicht geladen werden.");
      return response.blob();
    });
  };

  const exportFrame = async (target: "clipboard" | "file") => {
    if (!canExtract || busy.current) return;
    busy.current = true;
    setExporting(true);
    try {
      if (target === "clipboard") {
        if (!navigator.clipboard || typeof ClipboardItem === "undefined")
          throw new Error(
            "Die Zwischenablage ist hier nicht verfügbar. Speichere das Einzelbild als PNG.",
          );
        // Start the clipboard operation within the original click.
        await navigator.clipboard.write([new ClipboardItem({ "image/png": getFrame() })]);
        onMessage("Einzelbild kopiert.");
      } else {
        const notice = await saveFrame(await getFrame(), filename, time);
        if (notice) onMessage(notice);
      }
    } catch (problem) {
      onMessage(
        problem instanceof Error
          ? problem.message
          : "Das Einzelbild konnte nicht übernommen werden.",
      );
    } finally {
      busy.current = false;
      setExporting(false);
    }
  };

  const fail = () => {
    setError(true);
    setReady(false);
    setPlaying(false);
    onFrame(null);
  };

  return (
    <div className="gallery-motion">
      <div className="gallery-motion__stage" ref={imageArea}>
        <div
          className="gallery-motion__frame"
          style={{ width: dimensions.width * scale, height: dimensions.height * scale }}
        >
          {gif || error ? (
            <img
              ref={stillImage}
              key={`${frameSrc}:${retry}`}
              src={frameSrc}
              alt={filename}
              draggable={false}
              onLoad={(event) => {
                const { naturalWidth, naturalHeight } = event.currentTarget;
                if (playing && gifStarted.current === undefined)
                  gifStarted.current = performance.now();
                if (!playing && stillFrameTime === time && useStill)
                  reportStill(event.currentTarget, time);
                if (!dimensions.width || !dimensions.height)
                  setDimensions({ width: naturalWidth, height: naturalHeight });
                setReady(playing || stillFrameTime === time);
              }}
              onError={() => {
                if (gif && playing) fail();
                setFrameError(true);
                setReady(false);
                onFrame(null);
              }}
            />
          ) : (
            <video
              key={original}
              ref={videoRef}
              src={original}
              poster={poster}
              preload="metadata"
              controls
              playsInline
              aria-label={filename}
              onLoadedMetadata={({ currentTarget: video }) => {
                setDimensions({ width: video.videoWidth, height: video.videoHeight });
                if (Number.isFinite(video.duration)) {
                  setDuration(Math.round(video.duration * 1000));
                  if (time)
                    video.currentTime = Math.min(time / 1000, Math.max(0, video.duration - 0.001));
                }
              }}
              onLoadedData={({ currentTarget }) => handlePausedVideo(currentTarget)}
              onPlay={() => {
                setPlaying(true);
                onFrame(null);
              }}
              onPause={({ currentTarget }) => {
                setPlaying(false);
                handlePausedVideo(currentTarget);
              }}
              onSeeking={() => {
                presentedTime.current = undefined;
                setReady(false);
                onFrame(null);
              }}
              onSeeked={({ currentTarget }) => handlePausedVideo(currentTarget)}
              onError={fail}
            />
          )}
          {children}
        </div>
      </div>
      <div className="gallery-motion__controls">
        {error && (
          <div className="gallery-motion__status">
            <span role={serverFrames ? "status" : "alert"}>
              {serverFrames
                ? "Wiedergabe hier nicht verfügbar. Einzelbilder können geöffnet werden."
                : "Die Datei kann hier gerade nicht abgespielt werden."}
            </span>
            <button
              type="button"
              className="secondary-button"
              onClick={() => {
                onFrame(null);
                setReady(false);
                setError(false);
                setFrameError(false);
                setRetry(Date.now());
              }}
            >
              Erneut versuchen
            </button>
            <button type="button" className="secondary-button" onClick={onOpenLocation}>
              Speicherort öffnen
            </button>
          </div>
        )}
        {frameError && (
          <p role="alert" className="gallery-motion__status">
            Das Einzelbild konnte nicht angezeigt werden.
          </p>
        )}
        {serverFrames && (
          <input
            type="range"
            min={0}
            max={lastFrameTime}
            step={1}
            value={Math.min(time, lastFrameTime)}
            aria-label="Zeitposition im Video"
            aria-valuetext={formatMediaTime(time)}
            disabled={suspended || stepping}
            onChange={(event) => seek(Number(event.currentTarget.value))}
          />
        )}
        {gifAnimated && (
          <>
            <button
              type="button"
              className="secondary-button"
              disabled={suspended || (playing && !ready)}
              onClick={() => {
                if (playing) {
                  const elapsed =
                    gifStarted.current !== undefined
                      ? gifPosition(
                          performance.now() - gifStarted.current,
                          total,
                          details?.loop_count,
                        )
                      : 0;
                  seek(elapsed);
                } else {
                  // The browser decodes the original animation starting at frame zero.
                  gifStarted.current = undefined;
                  setGifPlayback(Date.now());
                  setReady(false);
                  onFrame(null);
                  setTime(0);
                  setPlaying(true);
                }
              }}
            >
              {playing ? "GIF pausieren" : "GIF abspielen"}
            </button>
            {total > 0 && (
              <input
                type="range"
                min={0}
                max={lastFrameTime}
                step={1}
                value={Math.min(time, lastFrameTime)}
                aria-label="Zeitposition im GIF"
                aria-valuetext={formatMediaTime(time)}
                disabled={playing || suspended}
                onChange={(event) => seek(Number(event.currentTarget.value))}
              />
            )}
          </>
        )}
        {faces.length > 0 && (
          <select
            aria-label="Zu einem Gesicht im Video springen"
            value=""
            disabled={suspended || (error && !serverFrames)}
            onChange={(event) => {
              const face = faces.find((item) => String(item.id) === event.currentTarget.value);
              if (face) seek(face.timeMs);
            }}
          >
            <option value="" disabled>
              Gesichter im Video
            </option>
            {faces.map((face) => (
              <option key={face.id} value={face.id}>
                {formatMediaTime(face.timeMs)} · {face.label}
              </option>
            ))}
          </select>
        )}
        {(details?.fps || details?.frame_times_ms?.length) && (
          <span className="gallery-motion__steps">
            <button
              type="button"
              className="secondary-button"
              aria-label="Vorheriges Einzelbild"
              title="Vorheriges Einzelbild"
              disabled={!canExtract || time === 0}
              onClick={() => void step(-1)}
            >
              ‹
            </button>
            <button
              type="button"
              className="secondary-button"
              aria-label="Nächstes Einzelbild"
              title="Nächstes Einzelbild"
              disabled={!canExtract || time >= lastFrameTime}
              onClick={() => void step(1)}
            >
              ›
            </button>
          </span>
        )}
        <button
          type="button"
          className="secondary-button"
          disabled={!canExtract || exporting}
          onClick={() => void exportFrame("clipboard")}
        >
          <Icon name="copy" size={16} /> Einzelbild kopieren
        </button>
        <button
          type="button"
          className="secondary-button"
          disabled={!canExtract || exporting}
          onClick={() => void exportFrame("file")}
        >
          PNG speichern …
        </button>
      </div>
    </div>
  );
}
