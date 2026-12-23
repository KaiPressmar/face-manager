import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { VisualIndexStatusProvider } from "./components/visual-search/VisualIndexStatus";
import { SuggestionActivityProvider } from "./components/clusters/SuggestionActivity";
import { AssignmentReviewActivityProvider } from "./components/clusters/AssignmentReviewActivity";
import { SemanticSearchStatusProvider } from "./components/visual-search/useSemanticSearchStatus";
import { UiPreferencesProvider } from "./hooks/useUiPreferences";
import { ThemeProvider } from "./theme/ThemeContext";
import { applyTheme, readCachedTheme, watchSystemTheme } from "./utils/theme";
import { installWorkspaceZoom } from "./utils/workspaceZoom";

import "./styles/theme.css";
import "./styles/global.css";
import "./styles/neon.css";
import "./styles/controls.css";
import "./styles/hologram.css";
import "./styles/responsive.css";
import "./styles/workflow.css";
import "./styles/workspace-theme.css";

// Apply any explicitly pinned theme before the first paint so a Light/Dark
// choice never flashes the wrong theme.
applyTheme(readCachedTheme());
watchSystemTheme();
installWorkspaceZoom();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeProvider>
      <UiPreferencesProvider>
        <SemanticSearchStatusProvider>
          <SuggestionActivityProvider>
            <AssignmentReviewActivityProvider>
              <VisualIndexStatusProvider>
                <App />
              </VisualIndexStatusProvider>
            </AssignmentReviewActivityProvider>
          </SuggestionActivityProvider>
        </SemanticSearchStatusProvider>
      </UiPreferencesProvider>
    </ThemeProvider>
  </React.StrictMode>,
);
