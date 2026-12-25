import { semanticModelProgress } from "../visual-search/semanticModelProgress";
import { modelPackageProgress } from "./modelPackageActivity";
import { useModelSetup } from "./useModelSetup";
import "./model-setup.css";

export default function ModelSetupAction() {
  const setup = useModelSetup();
  return <SearchSetupAction setup={setup} />;
}

export function SearchSetupAction({ setup }: { setup: ReturnType<typeof useModelSetup> }) {
  const { visual, semantic, index, ready, busy, loading, error, start, retry } = setup;
  const bytes =
    (visual.installed === false ? 14_000_000 : 0) +
    (semantic.status?.model_installed === false ? semantic.status.model_bytes : 0);
  const paused = index.status?.paused || semantic.status?.paused;
  const transfer =
    visual.operation?.state === "running" ? modelPackageProgress(visual.operation) : undefined;
  const activity = semantic.modelActivity;
  return (
    <div className="search-setup">
      <div>
        <strong role="status">
          {ready ? "Beide Suchen sind aktiviert" : "Bildähnlichkeit und Inhaltssuche"}
        </strong>
        <p>
          Finde ähnliche Fotos mit einem Beispielbild oder suche mit Worten wie „Hund am Strand“.
        </p>
        <p>
          Face Manager erstellt beide Suchindizes lokal im Hintergrund. Den Fortschritt siehst du
          unter „Aktivitäten → Fotoindizes“.
        </p>
        {!ready && paused && <p>Pausierte Analysen werden fortgesetzt.</p>}
        {transfer && <p>Bildähnlichkeit · {transfer.transfer || transfer.label}</p>}
        {activity?.state === "running" && (
          <p>Inhaltssuche · {semanticModelProgress(activity).text}</p>
        )}
        {error && <p role="alert">{error}</p>}
      </div>
      {!ready && (
        <div>
          {loading && error ? (
            <button type="button" className="secondary-button" onClick={retry}>
              Status erneut laden
            </button>
          ) : (
            <button
              type="button"
              className="primary-button"
              disabled={busy || loading}
              onClick={() => void start()}
            >
              {busy
                ? "Einrichtung läuft …"
                : loading
                  ? "Status wird geprüft …"
                  : bytes
                    ? "Suchmodelle laden und aktivieren"
                    : "Beide Suchen aktivieren"}
            </button>
          )}
          {!busy && !loading && bytes > 0 && <p>Download ca. {Math.round(bytes / 1_000_000)} MB</p>}
        </div>
      )}
    </div>
  );
}
