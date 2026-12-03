import SemanticSearchControls from "../visual-search/SemanticSearchControls";
import { useSemanticSearchStatus } from "../visual-search/useSemanticSearchStatus";

export default function SemanticSearchSettings() {
  const state = useSemanticSearchStatus();
  return <section className="settings-card" aria-labelledby="settings-semantic-search">
    <h3 id="settings-semantic-search" className="settings-card__title">Fotos nach Inhalt suchen</h3>
    <SemanticSearchControls state={state} allowClear />
  </section>;
}
