import { useCallback, useRef, useSyncExternalStore } from "react";

export interface ExternalStore<S> {
  subscribe(listener: () => void): () => void;
  getSnapshot(): S;
}

/**
 * Subscribe to a slice of an external store (contracts.md §6). The component re-renders only when
 * the selected value changes according to `isEqual` (default `Object.is`).
 */
export function useStoreSelector<S, T>(
  store: ExternalStore<S>,
  selector: (state: S) => T,
  isEqual: (a: T, b: T) => boolean = Object.is,
): T {
  const cache = useRef<{ state: S; selector: (s: S) => T; value: T } | null>(null);

  const getSelection = useCallback((): T => {
    const state = store.getSnapshot();
    const prev = cache.current;
    if (prev && prev.state === state && prev.selector === selector) return prev.value;
    const next = selector(state);
    const value = prev && isEqual(prev.value, next) ? prev.value : next;
    cache.current = { state, selector, value };
    return value;
  }, [store, selector, isEqual]);

  return useSyncExternalStore(store.subscribe.bind(store), getSelection, getSelection);
}
