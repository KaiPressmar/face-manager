import { useId, useRef } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import { countWithLabel } from "../../utils/germanFormatting";
import type { ReviewedImagePathCleanupStatus } from "../../utils/libraryMaintenance";
import "./LibraryMaintenance.css";

export default function ImagePathCleanupPreviewDialog({ busy, canClose = true, error, folder, progress, review, onConfirm, onClose }: {
  busy: boolean;
  canClose?: boolean;
  error?: string | null;
  folder?: string;
  progress?: string;
  review?: ReviewedImagePathCleanupStatus["review"];
  onConfirm: (token: string) => void;
  onClose: () => void;
}) {
  const heading = useId();
  const confirmation = useRef<HTMLElement>(null);
  useModalFocus(confirmation, onClose, canClose);
  return <div className="modal-backdrop">
    <section ref={confirmation} tabIndex={-1} className="settings-card library-maintenance-dialog"
      role="dialog" aria-modal="true" aria-labelledby={heading}>
      <h2 id={heading}>Auswirkungen der Bereinigung</h2>
      {folder && <p>Nur in diesem Ordner und seinen Unterordnern: <strong>{folder}</strong></p>}
      <p>Die Bereinigung entfernt Einträge aus der Bibliothek. Fehlt der letzte Speicherort eines Fotos, werden dessen Gesichter, Zuordnungen, Albumzugehörigkeiten und Favoriten-Markierung entfernt.</p>
      {error ? <p role="alert">{error}</p> : busy ? <p role="status">{progress || "Die Auswirkungen werden geprüft…"}</p>
        : review?.paths > 0 ? <>
          <ul>
            <li>{countWithLabel(review.paths, "fehlender Speicherort", "fehlende Speicherorte")}</li>
            <li>{countWithLabel(review.photos, "Foto vollständig betroffen", "Fotos vollständig betroffen")}</li>
            <li>{countWithLabel(review.faces, "Gesicht", "Gesichter")}, davon {countWithLabel(review.assignments,
              "bestätigte Personenzuordnung", "bestätigte Personenzuordnungen")}</li>
            <li>{countWithLabel(review.album_memberships, "Albumzugehörigkeit", "Albumzugehörigkeiten")}
              {review.album_covers > 0 && `, ${countWithLabel(review.album_covers, "Albumtitelbild", "Albumtitelbilder")}`}
              {(review.favorites ?? 0) > 0 && `, ${countWithLabel(review.favorites ?? 0, "Favorit", "Favoriten")}`}</li>
          </ul>
          <p>Face Manager prüft diese Auswahl vor dem Entfernen erneut. Bei Änderungen ist eine neue Vorschau erforderlich.</p>
        </> : <p>Es gibt keine sicher entfernbaren Einträge. Nicht erreichbare Laufwerke bleiben geschützt.</p>}
      <div className="settings-actions">
        <button type="button" className="secondary-button" data-initial-focus disabled={!canClose}
          onClick={onClose}>Abbrechen</button>
        <button type="button" className="primary-button settings-cleanup-confirmation"
          disabled={busy || !review?.paths || Boolean(error)}
          onClick={() => review && onConfirm(review.token)}>Fehlende Einträge entfernen</button>
      </div>
    </section>
  </div>;
}
