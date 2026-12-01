import { createContext } from "react";

export const VisualSearchNavigationContext = createContext<((imageIds: number[]) => void) | undefined>(undefined);
