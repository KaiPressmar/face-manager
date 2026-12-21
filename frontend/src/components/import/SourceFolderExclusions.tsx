import { useId, useMemo, useRef, useState } from "react";
import type { ImportSource } from "../../utils/importSources";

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

function FolderBranches({ folders, value, select, excluded, disabled }: {
  folders: Map<string, FolderBranch>;
  value: string;
  select: (path: string) => void;
  excluded: ReadonlySet<string>;
  disabled: boolean;
}) {
  return <ul className="source-folders__branches">
    {[...folders.values()].sort((a, b) => a.name.localeCompare(b.name, "de")).map(({ name, path, children }) =>
      <FolderBranchRow key={path} name={name} path={path} children={children}
        value={value} select={select} excluded={excluded} disabled={disabled} />)}
  </ul>;
}

function FolderBranchRow({ name, path, children, value, select, excluded, disabled }: FolderBranch &
  Omit<Parameters<typeof FolderBranches>[0], "folders">) {
  const [expanded, setExpanded] = useState(false);
  return <li>
    <div className="source-folders__row">
      {children.size > 0 && <button type="button" className="secondary-button source-folders__disclosure"
        aria-label={`Unterordner von ${path}`} aria-expanded={expanded} disabled={disabled}
        onClick={() => setExpanded(!expanded)}>{expanded ? "▾" : "▸"}</button>}
      <button type="button" className="secondary-button" aria-pressed={value === path} disabled={disabled}
        onClick={() => select(path)} title={path}>{name}{excluded.has(path) && " · Ausgeschlossen"}</button>
    </div>
    {expanded && <FolderBranches folders={children} value={value} select={select} excluded={excluded} disabled={disabled} />}
  </li>;
}

export default function SourceFolderExclusions({ source, saving, blocked, feedback, save }: {
  source: ImportSource;
  saving: boolean;
  blocked: boolean;
  feedback?: { message: string; tone: "pending" | "success" | "error" };
  save: (relativePath: string, excluded: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState("");
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const noticeId = useId();
  const excluded = useMemo(() => new Set(source.excluded_folders), [source.excluded_folders]);
  const folders = useMemo(() => open ? groupFolders([
    ...(source.known_folders ?? []), ...excluded,
  ]) : new Map<string, FolderBranch>(), [open, source.known_folders, excluded]);
  const windowsDisplayPath = /^(?:[a-z]:\\|\\\\)/i.test(source.folder_path);
  const target = (windowsDisplayPath ? path.replace(/\\/g, "/") : path).replace(/\/+$/, "");
  const explicitlyExcluded = excluded.has(target);
  const excludedAncestor = [...excluded].find((folder) => target.startsWith(`${folder}/`));
  const cannotSubmit = saving || blocked || !target.trim() || Boolean(excludedAncestor && !explicitlyExcluded);
  const selectFolder = (relativePath: string) => {
    setPath(relativePath);
    inputRef.current?.focus();
  };

  return <details className="managed-sources__editor source-folders" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Unterordner und Ausnahmen{excluded.size > 0 && ` (${excluded.size})`}</summary>
    {open && <>
      {folders.size > 0 ? <FolderBranches folders={folders} value={target} select={selectFolder} excluded={excluded} disabled={saving} />
        : <p>Noch keine Unterordner bekannt. Du kannst einen Pfad eingeben.</p>}
      <form className="source-folders__form" onSubmit={(event) => {
        event.preventDefault();
        if (!cannotSubmit) save(target, !explicitlyExcluded);
      }}>
        <label htmlFor={inputId}>Pfad relativ zu diesem Bilderordner</label>
        <input ref={inputRef} id={inputId} type="text" value={path} placeholder="zum Beispiel: Reisen/2024"
          onChange={(event) => setPath(event.target.value)} aria-describedby={noticeId}
          autoComplete="off" spellCheck={false} readOnly={saving} />
        {target && <p className="managed-sources__path">{source.folder_path} / {target}</p>}
        <p id={noticeId}>{excludedAncestor && !explicitlyExcluded
          ? `Dieser Zweig ist bereits über „${excludedAncestor}“ ausgeschlossen.`
          : explicitlyExcluded ? "Auch Regeln anderer Quellen können diesen Zweig weiterhin ausschließen."
          : "Der Ordner muss nicht erreichbar sein. Der Ausschluss gilt auch für seine Unterordner; bereits importierte Fotos bleiben erhalten."}</p>
        {blocked && <p>Schließe zuerst die laufende Prüfung oder die Änderung des Speicherorts ab.</p>}
        {feedback && <p className={feedback.tone === "error" ? "folder-picker-modal__error" : "folder-picker-modal__status"}
          role={feedback.tone === "error" ? "alert" : "status"}>{feedback.message}</p>}
        <div className="managed-sources__actions">
          <button type="submit" className="secondary-button" aria-disabled={cannotSubmit}>
            {explicitlyExcluded ? "Wieder einbeziehen" : "Unterordner ausschließen"}
          </button>
        </div>
      </form>
    </>}
  </details>;
}
