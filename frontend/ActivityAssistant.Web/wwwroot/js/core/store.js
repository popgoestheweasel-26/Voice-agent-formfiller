/**
 * A minimal state store with the same interface the app's logic was written against
 * (getState / setState / subscribe), without any framework.
 *
 *   const useThing = create((set, get) => ({ count: 0, add: () => set((s) => ({ count: s.count + 1 })) }));
 *   useThing.getState().count; useThing.setState({ count: 2 }); useThing.subscribe((state, prev) => ...);
 *
 * setState merges a partial object (or the result of a function of the state) into the state.
 * Listeners run after every change, with the new and the previous state.
 */
export function create(init) {
  let state;
  const listeners = new Set();

  const getState = () => state;
  const setState = (partial, replace = false) => {
    const next = typeof partial === "function" ? partial(state) : partial;
    if (next === state || next == null) return;
    const prev = state;
    state = replace ? next : Object.assign({}, state, next);
    for (const l of [...listeners]) {
      // A screen that fails to draw must not stop the logic that changed the state (a meeting
      // being recorded, a voice session) nor the other screens: report it and go on.
      try {
        l(state, prev);
      } catch (e) {
        reportListenerError(e);
      }
    }
  };
  const subscribe = (listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  };

  // Callable like the original hook: useThing(selector) returns the selected part now.
  const store = (selector = (s) => s) => selector(state);
  store.getState = getState;
  store.setState = setState;
  store.subscribe = subscribe;
  state = init(setState, getState, store);
  return store;
}

/** Errors of listeners go to the page's error reporting (the console), without being thrown. */
let reportListenerError = (e) => {
  if (typeof globalThis.reportError === "function") globalThis.reportError(e);
  else console.error(e);
};

/** Test hook: where listener errors go. */
export function onListenerError(handler) {
  reportListenerError = handler;
}

/** Calls `onChange(selected)` whenever the selected part of the state changes (and once now). */
export function watch(store, selector, onChange, equal = Object.is) {
  let last = selector(store.getState());
  onChange(last, undefined);
  return store.subscribe((s) => {
    const next = selector(s);
    if (!equal(next, last)) {
      const prev = last;
      last = next;
      onChange(next, prev);
    }
  });
}

/** Shallow equality for arrays and plain objects (for `watch` on several values). */
export function shallow(a, b) {
  if (Object.is(a, b)) return true;
  if (typeof a !== "object" || typeof b !== "object" || !a || !b) return false;
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => Object.is(a[k], b[k]));
}
