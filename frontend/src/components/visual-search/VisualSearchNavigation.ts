import { createContext } from "react";

export const VisualSearchNavigationContext = createContext<((imageIds: number[], kind?: "semantic") => void) | undefined>(undefined);
