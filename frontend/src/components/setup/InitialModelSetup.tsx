import { useEffect, useRef, useState } from "react";
import { useModalFocus } from "../../hooks/useModalFocus";
import SemanticSearchControls from "../visual-search/SemanticSearchControls";
import { useModelSetup } from "./useModelSetup";
import { SearchSetupAction } from "./ModelSetupAction";
import {
  updateVisualSearchSettings,
  visualSearchStatusLabel,
} from "../visual-search/visualSearchApi";
import { FaceModelSetup, VisualModelSetup } from "./ModelPackageControls";
import { useModelPackage } from "./useModelPackage";

export default function InitialModelSetup({ onClose }: { onClose: () => void }) {
  const face = useModelPackage("face");
  const setup = useModelSetup();
  const { visual, semantic, index } = setup;
  const [visualError, setVisualError] = useState("");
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

  const ready = face.installed && setup.ready;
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
              Wähle, wie du deine Fotos finden möchtest. Deine Fotos bleiben auf diesem Gerät.
            </p>
          </div>
        </header>
        <div className="update-modal__content model-setup__cards">
          <SearchSetupAction setup={setup} />
          <details className="model-package-import">
            <summary>Suchmodelle einzeln einrichten</summary>
            <section className="settings-card" aria-label="Ähnliche Fotos">
              <h3 className="settings-card__title">Ähnliche Fotos</h3>
              <VisualModelSetup model={visual} onInstalled={index.refresh} onLeave={onClose} />
              {visual.installed &&
                index.status &&
                (index.status.enabled ? (
                  <p>{visualSearchStatusLabel(index.status)}</p>
                ) : (
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={index.busy}
                    onClick={async () => {
                      setVisualError("");
                      try {
                        await index.change(() => updateVisualSearchSettings({ enabled: true }));
                      } catch {
                        setVisualError("Die Bildsuche konnte nicht aktiviert werden.");
                      }
                    }}
                  >
                    Bildsuche aktivieren
                  </button>
                ))}
              {visualError && <p role="alert">{visualError}</p>}
            </section>
            <section className="settings-card" aria-label="Fotos nach Inhalt suchen">
              <h3 className="settings-card__title">Fotos nach Inhalt suchen</h3>
              <SemanticSearchControls state={semantic} onLeave={onClose} />
            </section>
          </details>
          <section className="settings-card" aria-label="Gesichtserkennung">
            <h3 className="settings-card__title">Gesichtserkennung</h3>
            <FaceModelSetup model={face} onLeave={onClose} />
          </section>
        </div>
        <footer className="update-modal__footer model-setup__footer">
          {!ready && <p>Später unter „Einstellungen → Modelle und Suche“.</p>}
          <button type="button" className="secondary-button" data-initial-focus onClick={onClose}>
            {setup.busy || face.busy
              ? "Im Hintergrund fortfahren"
              : ready
                ? "Fertig"
                : "Später einrichten"}
          </button>
        </footer>
      </section>
    </div>
  );
}
