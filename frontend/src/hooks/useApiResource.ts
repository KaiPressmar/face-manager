import { useCallback, useEffect, useRef, useState } from "react";
import { createApiResource, type ApiResourceState, type TopicReaction } from "../utils/apiResource";
import { subscribeToTopic, type EventTopic } from "../utils/events";

export interface UseApiResourceOptions {
  /** Server-sent-event topics that trigger a reload (via the shared event connection). */
  topics?: readonly EventTopic[];
  /** Inspect a topic payload; return false to ignore it or "reset" to also clear the data. */
  shouldReload?: (topic: EventTopic, payload: any) => TopicReaction;
  /** Coalesce bursts of topic events into one reload. */
  debounceMs?: number;
  /** While false nothing is loaded or subscribed. */
  active?: boolean;
  fallbackError?: string;
}

/**
 * Loads server state with `loader` (use `requestJson` inside it so German error
 * texts and 409/503 handling stay in one place). A new `key`, a topic event or
 * `reload()` aborts the running request, so stale responses are dropped.
 * Previous data stays visible while a reload is running.
 */
export function useApiResource<T>(
  key: string,
  loader: (signal: AbortSignal) => Promise<T>,
  {
    topics,
    shouldReload,
    debounceMs = 100,
    active = true,
    fallbackError,
  }: UseApiResourceOptions = {},
) {
  const [state, setState] = useState<ApiResourceState<T>>({
    data: undefined,
    error: "",
    loading: true,
  });
  const latest = useRef({ loader, shouldReload });
  const stateRef = useRef(state);
  stateRef.current = state;
  const startedKey = useRef<string | null>(null);
  latest.current = { loader, shouldReload };
  const reloadRef = useRef<() => void>(() => undefined);
  const topicKey = (topics ?? []).join(",");

  useEffect(() => {
    if (!active) return;
    const resource = createApiResource<T, EventTopic>({
      loader: (signal) => latest.current.loader(signal),
      topics: topicKey ? (topicKey.split(",") as EventTopic[]) : [],
      subscribe: subscribeToTopic,
      shouldReload: (topic, payload) => latest.current.shouldReload?.(topic, payload) ?? true,
      debounceMs,
      fallbackError,
      onChange: setState,
    });
    reloadRef.current = resource.reload;
    // A reactivated view keeps showing its last data; a new key starts empty.
    resource.start(
      startedKey.current === key ? stateRef.current : { data: undefined, error: "", loading: true },
    );
    startedKey.current = key;
    return () => {
      reloadRef.current = () => undefined;
      resource.stop();
    };
  }, [key, active, topicKey, debounceMs, fallbackError]);

  const reload = useCallback(() => reloadRef.current(), []);
  return { ...state, reload };
}
