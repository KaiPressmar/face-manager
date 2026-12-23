import SemanticSearchControls from "../visual-search/SemanticSearchControls";
import { useSemanticSearchStatus } from "../visual-search/useSemanticSearchStatus";

export default function SemanticSearchSettings() {
  const state = useSemanticSearchStatus();
  return (
    <section className="settings-card" aria-labelledby="settings-inhaltssuche">
      <h4 id="settings-inhaltssuche" tabIndex={-1} className="settings-card__title">
        Fotos nach Inhalt suchen
      </h4>
      <SemanticSearchControls state={state} allowClear />
    </section>
  );
}
