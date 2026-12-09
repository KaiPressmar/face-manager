import { createContext } from "react";

/** Extra context for "In Bilder öffnen"; the favorites filter of the search scope stays active. */
export interface VisualSearchOpenOptions {
  favoritesOnly?: true;
}

export const VisualSearchNavigationContext = createContext<
  ((imageIds: number[], kind?: "semantic", options?: VisualSearchOpenOptions) => void) | undefined
>(undefined);
