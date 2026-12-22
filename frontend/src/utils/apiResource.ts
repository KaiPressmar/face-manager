export interface ApiResourceState<T> {
  data: T | undefined;
  error: string;
  loading: boolean;
}

/** `"reset"` also drops the current data before reloading (e.g. after a library swap). */
export type TopicReaction = boolean | "reset";

export interface ApiResourceOptions<T, Topic extends string> {
  loader: (signal: AbortSignal) => Promise<T>;
  topics?: readonly Topic[];
  subscribe?: (topic: Topic, handler: (payload: any) => void) => () => void;
  shouldReload?: (topic: Topic, payload: any) => TopicReaction;
  /** Bursts of topic events within this window cause a single reload. */
  debounceMs?: number;
  fallbackError?: string;
  onChange: (state: ApiResourceState<T>) => void;
}

/**
 * Framework-free loader state machine behind `useApiResource`: each load aborts
 * its predecessor, so a response that arrives after a newer load started (or
 * after `stop`) never reaches the state.
 */
export function createApiResource<T, Topic extends string = string>(
  options: ApiResourceOptions<T, Topic>,
) {
  const {
    loader,
    topics = [],
    subscribe,
    shouldReload,
    debounceMs = 0,
    fallbackError = "Daten konnten nicht geladen werden.",
    onChange,
  } = options;
  let state: ApiResourceState<T> = { data: undefined, error: "", loading: true };
  let controller: AbortController | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let pendingReset = false;
  let stopped = true;
  const unsubscribers: Array<() => void> = [];

  const update = (next: Partial<ApiResourceState<T>>) => {
    state = { ...state, ...next };
    onChange(state);
  };

  const load = () => {
    controller?.abort();
    const current = new AbortController();
    controller = current;
    update({ loading: true, error: "" });
    loader(current.signal).then(
      (data) => {
        if (!current.signal.aborted) update({ data, loading: false });
      },
      (failure) => {
        if (current.signal.aborted) return;
        update({
          error: failure instanceof Error ? failure.message : fallbackError,
          loading: false,
        });
      },
    );
  };

  const flush = () => {
    timer = undefined;
    if (stopped) return;
    if (pendingReset) update({ data: undefined });
    pendingReset = false;
    load();
  };

  const onTopic = (topic: Topic, payload: unknown) => {
    const reaction = shouldReload ? shouldReload(topic, payload) : true;
    if (!reaction) return;
    if (reaction === "reset") pendingReset = true;
    if (debounceMs <= 0) {
      flush();
      return;
    }
    if (timer === undefined) timer = setTimeout(flush, debounceMs);
  };

  return {
    start(initial?: ApiResourceState<T>) {
      stopped = false;
      if (initial) state = { ...initial, loading: true };
      if (subscribe)
        for (const topic of topics)
          unsubscribers.push(subscribe(topic, (payload) => onTopic(topic, payload)));
      load();
    },
    reload: () => {
      if (!stopped) load();
    },
    stop() {
      stopped = true;
      controller?.abort();
      controller = null;
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
      unsubscribers.splice(0).forEach((unsubscribe) => unsubscribe());
    },
  };
}
