import { useEffect, useId, useMemo, useRef, useState } from "react";
import { countWithLabel } from "../../utils/germanFormatting";
import {
  confirmImportSourceCatalogVisibility,
  previewImportSourceCatalogVisibility,
  type CatalogVisibilityPreview,
  type ImportSource,
} from "../../utils/importSources";
import ConfirmActionDialog from "../shared/ConfirmActionDialog";
import FolderPathCleanup from "./FolderPathCleanup";

interface FolderBranch {
  name: string;
  path: string;
  children: Map<string, FolderBranch>;
}

function groupFolders(paths: readonly string[]) {
  const roots = new Map<string, FolderBranch>();
  for (const path of paths) {
    let siblings = roots;
    let relativePath = "";
    for (const name of path.split("/")) {
      relativePath = relativePath ? `${relativePath}/${name}` : name;
      let folder = siblings.get(name);
      if (!folder) {
        folder = { name, path: relativePath, children: new Map() };
        siblings.set(name, folder);
      }
      siblings = folder.children;
    }
  }
  return roots;
}

function FolderBranches({
  folders,
  value,
  select,
  excluded,
  hidden,
  disabled,
}: {
  folders: Map<string, FolderBranch>;
  value: string;
  select: (path: string) => void;
  excluded: ReadonlySet<string>;
  hidden: ReadonlySet<string>;
  disabled: boolean;
}) {
  return (
    <ul className="source-folders__branches">
      {[...folders.values()]
        .sort((a, b) => a.name.localeCompare(b.name, "de"))
        .map(({ name, path, children }) => (
          <FolderBranchRow
            key={path}
            name={name}
            path={path}
            children={children}
            value={value}
            select={select}
            excluded={excluded}
            hidden={hidden}
            disabled={disabled}
          />
        ))}
    </ul>
  );
}

function FolderBranchRow({
  name,
  path,
  children,
  value,
  select,
  excluded,
  hidden,
  disabled,
}: FolderBranch & Omit<Parameters<typeof FolderBranches>[0], "folders">) {
  const [expanded, setExpanded] = useState(false);
  return (
    <li>
      <div className="source-folders__row">
        {children.size > 0 && (
          <button
            type="button"
            className="secondary-button source-folders__disclosure"
            aria-label={`Unterordner von ${path}`}
            aria-expanded={expanded}
            disabled={disabled}
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? "▾" : "▸"}
          </button>
        )}
        <button
          type="button"
          className="secondary-button"
          aria-pressed={value === path}
          disabled={disabled}
          onClick={() => select(path)}
          title={path}
        >
          {name}
          {excluded.has(path) && " · Ausgeschlossen"}
          {hidden.has(path) && " · Ausgeblendet"}
        </button>
      </div>
      {expanded && (
        <FolderBranches
          folders={children}
          value={value}
          select={select}
          excluded={excluded}
          hidden={hidden}
          disabled={disabled}
        />
      )}
    </li>
  );
}

export default function SourceFolderExclusions({
  source,
  libraryId,
  saving,
  blocked,
  feedback,
  save,
  onCatalogChanged,
}: {
  source: ImportSource;
  libraryId: string;
  saving: boolean;
  blocked: boolean;
  feedback?: { message: string; tone: "pending" | "success" | "error" };
  save: (relativePath: string, excluded: boolean) => void;
  onCatalogChanged: (source: ImportSource) => void;
}) {
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState("");
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const noticeId = useId();
  const catalogActionRef = useRef<HTMLButtonElement>(null);
  const previewRequest = useRef<AbortController>();
  const [preview, setPreview] = useState<CatalogVisibilityPreview>();
  const [previewLoading, setPreviewLoading] = useState(false);
  const [catalogFeedback, setCatalogFeedback] = useState<{ message: string; error?: boolean }>();
  useEffect(() => () => previewRequest.current?.abort(), []);
  const excluded = useMemo(() => new Set(source.excluded_folders), [source.excluded_folders]);
  const hidden = useMemo(
    () => new Set(source.catalog_hidden_folders),
    [source.catalog_hidden_folders],
  );
  const folders = useMemo(
    () =>
      open
        ? groupFolders([...(source.known_folders ?? []), ...excluded, ...hidden])
        : new Map<string, FolderBranch>(),
    [open, source.known_folders, excluded, hidden],
  );
  const windowsDisplayPath = /^(?:[a-z]:\\|\\\\)/i.test(source.folder_path);
  const target = (windowsDisplayPath ? path.replace(/\\/g, "/") : path).replace(/\/+$/, "");
  const explicitlyExcluded = excluded.has(target);
  const excludedAncestor = [...excluded].find((folder) => target.startsWith(`${folder}/`));
  const explicitlyHidden = hidden.has(target);
  const hiddenAncestor = [...hidden].find((folder) => target.startsWith(`${folder}/`));
  const editing = saving || previewLoading;
  const cannotSubmit =
    editing || blocked || !target.trim() || Boolean(excludedAncestor && !explicitlyExcluded);
  const cannotPreview =
    editing || blocked || !target.trim() || Boolean(hiddenAncestor && !explicitlyHidden);
  const selectFolder = (relativePath: string) => {
    setPath(relativePath);
    setCatalogFeedback(undefined);
    inputRef.current?.focus();
  };

  async function checkCatalogVisibility() {
    if (cannotPreview || previewRequest.current) return;
    const request = new AbortController();
    previewRequest.current = request;
    setCatalogFeedback(undefined);
    setPreviewLoading(true);
    try {
      const result = await previewImportSourceCatalogVisibility(
        source.id,
        libraryId,
        target,
        !explicitlyHidden,
        request.signal,
      );
      if (!request.signal.aborted) setPreview(result);
    } catch (error) {
      if (!request.signal.aborted)
        setCatalogFeedback({
          message:
            error instanceof Error ? error.message : "Die Vorschau konnte nicht geladen werden.",
          error: true,
        });
    } finally {
      previewRequest.current = undefined;
      if (!request.signal.aborted) setPreviewLoading(false);
    }
  }

  return (
    <details
      className="managed-sources__editor source-folders"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        Unterordner und Ausnahmen
        {excluded.size + hidden.size > 0 && ` (${excluded.size + hidden.size})`}
      </summary>
      {open && (
        <>
          {folders.size > 0 ? (
            <FolderBranches
              folders={folders}
              value={target}
              select={selectFolder}
              excluded={excluded}
              hidden={hidden}
              disabled={editing}
            />
          ) : (
            <p>Noch keine Unterordner bekannt. Du kannst einen Pfad eingeben.</p>
          )}
          <form
            className="source-folders__form"
            onSubmit={(event) => {
              event.preventDefault();
              if (!cannotSubmit) save(target, !explicitlyExcluded);
            }}
          >
            <label htmlFor={inputId}>Pfad relativ zu diesem Bilderordner</label>
            <input
              ref={inputRef}
              id={inputId}
              type="text"
              value={path}
              placeholder="zum Beispiel: Reisen/2024"
              onChange={(event) => {
                setPath(event.target.value);
                setCatalogFeedback(undefined);
              }}
              aria-describedby={noticeId}
              autoComplete="off"
              spellCheck={false}
              readOnly={editing}
            />
            {target && (
              <p className="managed-sources__path">
                {source.folder_path} / {target}
              </p>
            )}
            <p id={noticeId}>
              {excludedAncestor && !explicitlyExcluded
                ? `Dieser Zweig ist bereits über „${excludedAncestor}“ ausgeschlossen.`
                : explicitlyExcluded
                  ? "Auch Regeln anderer Quellen können diesen Zweig weiterhin ausschließen."
                  : "Der Ordner muss nicht erreichbar sein. Der Ausschluss gilt auch für seine Unterordner; bereits importierte Fotos bleiben erhalten."}
            </p>
            {blocked && (
              <p>Schließe zuerst die laufende Prüfung oder die Änderung des Speicherorts ab.</p>
            )}
            {feedback && (
              <p
                className={
                  feedback.tone === "error"
                    ? "folder-picker-modal__error"
                    : "folder-picker-modal__status"
                }
                role={feedback.tone === "error" ? "alert" : "status"}
              >
                {feedback.message}
              </p>
            )}
            <div className="managed-sources__actions">
              <button type="submit" className="secondary-button" aria-disabled={cannotSubmit}>
                {explicitlyExcluded ? "Wieder einbeziehen" : "Unterordner ausschließen"}
              </button>
            </div>
            <p>
              {hiddenAncestor && !explicitlyHidden
                ? `Dieser Zweig ist bereits über „${hiddenAncestor}“ ausgeblendet.`
                : "Ausblenden ändert nur die Bibliotheksansichten, nicht den Import. Dateien und Zuordnungen bleiben erhalten."}
            </p>
            {previewLoading && <p role="status">Auswirkungen werden geprüft …</p>}
            {catalogFeedback && (
              <p
                className={
                  catalogFeedback.error
                    ? "folder-picker-modal__error"
                    : "folder-picker-modal__status"
                }
                role={catalogFeedback.error ? "alert" : "status"}
              >
                {catalogFeedback.message}
              </p>
            )}
            <button
              ref={catalogActionRef}
              type="button"
              className="secondary-button"
              aria-disabled={cannotPreview}
              onClick={() => void checkCatalogVisibility()}
            >
              {explicitlyHidden ? "In Bibliothek einblenden …" : "Aus Bibliothek ausblenden …"}
            </button>
          </form>
          {target.trim() && (
            <FolderPathCleanup
              key={target}
              sourceId={source.id}
              libraryId={libraryId}
              folder={source.folder_path}
              relativePath={target}
              disabled={editing || blocked}
            />
          )}
        </>
      )}
      {preview && (
        <ConfirmActionDialog
          title={
            preview.hidden
              ? "Ordnerzweig aus Bibliothek ausblenden?"
              : "Ordnerzweig in Bibliothek einblenden?"
          }
          confirmLabel={preview.hidden ? "Aus Bibliothek ausblenden" : "In Bibliothek einblenden"}
          returnFocusRef={catalogActionRef}
          onClose={() => setPreview(undefined)}
          onConfirm={async () => {
            const updated = await confirmImportSourceCatalogVisibility(
              source.id,
              libraryId,
              preview,
            );
            onCatalogChanged(updated);
            setCatalogFeedback({
              message: preview.hidden
                ? "Ordnerzweig ausgeblendet."
                : "Ausblendung für diesen Zweig entfernt.",
            });
          }}
        >
          <p className="managed-sources__path">
            {source.folder_path} / {preview.relative_path}
          </p>
          <p>
            {countWithLabel(preview.locations, "Speicherort", "Speicherorte")} betroffen.{" "}
            {countWithLabel(preview.photos, "Foto ändert", "Fotos ändern")} dadurch die
            Sichtbarkeit.
          </p>
          {preview.photos_with_other_locations > 0 && (
            <p>
              {countWithLabel(preview.photos_with_other_locations, "Foto bleibt", "Fotos bleiben")}{" "}
              über andere Speicherorte sichtbar.
            </p>
          )}
          <p>Dateien und Zuordnungen bleiben erhalten. Importregeln werden nicht geändert.</p>
          <p>
            {preview.hidden
              ? "Die Regel gilt auch für noch nicht neu verknüpfte Speicherorte dieses Bilderordners. Du kannst sie hier wieder entfernen."
              : "Fotos, die noch über eine andere Regel ausgeblendet sind, bleiben ausgeblendet."}
          </p>
        </ConfirmActionDialog>
      )}
    </details>
  );
}
