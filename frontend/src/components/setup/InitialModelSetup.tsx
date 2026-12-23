import { useEffect, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import SemanticSearchControls from "../visual-search/SemanticSearchControls";
import { useSemanticSearchStatus } from "../visual-search/useSemanticSearchStatus";
import { FaceModelSetup, VisualModelSetup } from "./ModelPackageControls";
import { useModelPackage } from "./useModelPackage";

export default function InitialModelSetup({ onClose }: { onClose: () => void }) {
  const face = useModelPackage("face");
  const visual = useModelPackage("visual");
  const semantic = useSemanticSearchStatus();
  const [open, setOpen] = useState(false);
  const dialog = useRef<HTMLElement>(null);

  useEffect(() => {
    if (
      face.installed === false ||
      visual.installed === false ||
      semantic.status?.model_installed === false
    )
      setOpen(true);
  }, [face.installed, visual.installed, semantic.status]);

  useModalFocus(dialog, onClose, true, open);
  if (!open) return null;

  const ready = face.installed && visual.installed && semantic.status?.model_installed;
  return (
    <div className="modal-backdrop">
      <section
        className="update-modal model-setup"
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-setup-title"
        aria-describedby="model-setup-description"
      >
        <header className="update-modal__header model-setup__header">
          <div>
            <h2 id="model-setup-title">Modelle einrichten</h2>
            <p id="model-setup-description">
              Wähle die Funktionen, die du einrichten möchtest. Deine Fotos bleiben auf diesem
              Gerät.
            </p>
          </div>
        </header>
        <div className="update-modal__content model-setup__cards">
          <section className="settings-card" aria-label="Gesichtserkennung">
            <h3 className="settings-card__title">Gesichtserkennung</h3>
            <FaceModelSetup model={face} collapsible onLeave={onClose} />
          </section>
          <section className="settings-card" aria-label="Ähnliche Fotos">
            <h3 className="settings-card__title">Ähnliche Fotos</h3>
            {visual.installed === false && (
              <p>Die Suche mit Beispielbildern kannst du nach dem Download aktivieren.</p>
            )}
            <VisualModelSetup model={visual} onLeave={onClose} />
          </section>
          <section className="settings-card" aria-label="Fotos nach Inhalt suchen">
            <h3 className="settings-card__title">Fotos nach Inhalt suchen</h3>
            <SemanticSearchControls state={semantic} onLeave={onClose} />
          </section>
        </div>
        <footer className="update-modal__footer model-setup__footer">
          {!ready && (
            <p>
              Du findest die Modelle später unter „Einstellungen → Daten und Wartung → Modelle“.
            </p>
          )}
          <button type="button" className="secondary-button" data-initial-focus onClick={onClose}>
            {ready ? "Fertig" : "Später einrichten"}
          </button>
        </footer>
      </section>
    </div>
  );
}
