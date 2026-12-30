/**
 * Answers to option searches (clients, deals, companies, research), shared by every field:
 * opening a list again, or a search typed before, shows the options at once with no request.
 */
const CACHE_MS = 5 * 60_000;
const cache = new Map();

export function fromCache(key) {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < CACHE_MS) return hit.options;
  cache.delete(key);
  return undefined;
}

export function toCache(key, options) {
  cache.set(key, { at: Date.now(), options });
}

/** Forget every answer (after the CRM client lists were reloaded, for example). */
export function clearOptionCache() {
  cache.clear();
}
