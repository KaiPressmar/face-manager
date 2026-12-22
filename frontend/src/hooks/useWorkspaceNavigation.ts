import { createContext, useCallback, useContext, useLayoutEffect, useRef } from "react";
import type { AppPage } from "../utils/navigation";

export type WorkspaceScope = AppPage | "person-directory";

export interface WorkspaceBinding<T = unknown> {
  capture: () => T;
  /** Intended position while a restored page is still rebuilding. */
  captureScrollTop?: () => number | undefined;
  restore: (snapshot: T | undefined) => void;
}

export interface WorkspaceNavigationContextValue {
  register: (scope: WorkspaceScope, binding: WorkspaceBinding) => () => void;
  checkpoint: (scope: WorkspaceScope) => void;
  replaceWithOverview: (scope: WorkspaceScope) => void;
}

export const WorkspaceNavigationContext = createContext<WorkspaceNavigationContextValue | null>(
  null,
);

/** Capture the live page at its history boundary. Keep dialogs outside snapshots. */
export function useWorkspaceNavigation<T>(scope: WorkspaceScope, binding: WorkspaceBinding<T>) {
  const context = useContext(WorkspaceNavigationContext);
  const current = useRef(binding);
  useLayoutEffect(() => {
    current.current = binding;
  });
  useLayoutEffect(
    () =>
      context?.register(scope, {
        capture: () => current.current.capture(),
        captureScrollTop: () => current.current.captureScrollTop?.(),
        restore: (value) => current.current.restore(value as T | undefined),
      }),
    [context, scope],
  );
  return {
    checkpoint: useCallback(() => context?.checkpoint(scope), [context, scope]),
    replaceWithOverview: useCallback(() => context?.replaceWithOverview(scope), [context, scope]),
  };
}
