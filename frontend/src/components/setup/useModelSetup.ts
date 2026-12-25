import { useState } from "react";
import { getVerifiedWorkspaceLibraryId } from "../../utils/events";
import { useVisualIndexStatus } from "../visual-search/VisualIndexStatus";
import {
  downloadSemanticSearchModel,
  updateSemanticSearch,
} from "../visual-search/semanticSearchApi";
import { useSemanticSearchStatus } from "../visual-search/useSemanticSearchStatus";
import { updateVisualSearchSettings } from "../visual-search/visualSearchApi";
import { searchConfigured, setupSearch } from "./setupSearch";
import { useModelPackage } from "./useModelPackage";

export function useModelSetup() {
  const visual = useModelPackage("visual");
  const index = useVisualIndexStatus();
  const semantic = useSemanticSearchStatus();
  const [actionError, setActionError] = useState("");
  const readError = visual.readError || index.error || semantic.error;
  const loading =
    Boolean(readError) || visual.installed === undefined || !index.status || !semantic.status;
  const busy = visual.busy || index.busy || semantic.busy;
  const ready =
    searchConfigured(visual.installed, index.status) &&
    searchConfigured(semantic.status?.model_installed, semantic.status);
  const retry = () => {
    setActionError("");
    visual.retry();
    index.refresh();
    semantic.retry();
  };

  const start = async () => {
    if (busy || ready || loading) return;
    setActionError("");
    const library = getVerifiedWorkspaceLibraryId();
    const sameLibrary = () => library === getVerifiedWorkspaceLibraryId();

    // A failed download must not prevent the other search from becoming usable.
    // Reuse the shared controllers so progress remains visible in Activities.
    try {
      await Promise.all([
        setupSearch(
          visual.installed,
          index.status,
          async () => {
            const installed = await visual.install();
            if (installed) index.refresh();
            return installed;
          },
          (change) => index.change(() => updateVisualSearchSettings(change)),
          sameLibrary,
        ),
        setupSearch(
          semantic.status.model_installed,
          semantic.status,
          () =>
            semantic.change(async () => {
              const result = await downloadSemanticSearchModel();
              if (!result.model_installed)
                throw new Error("Das Modell für die Inhaltssuche fehlt noch.");
              return result;
            }, "download"),
          (change) => semantic.change(() => updateSemanticSearch(change)),
          sameLibrary,
        ),
      ]);
    } catch (failure) {
      setActionError(
        failure instanceof Error ? failure.message : "Die Suche konnte nicht aktiviert werden.",
      );
    }
  };

  const error =
    readError || (!ready && (actionError || visual.error || semantic.actionError)) || "";
  return { visual, index, semantic, ready, loading, busy, error, start, retry };
}
