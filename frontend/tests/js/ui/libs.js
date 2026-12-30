// Loads the site's real jQuery, Select2 and Bootstrap (from wwwroot/lib) into the jsdom window,
// so the UI tests exercise the same libraries the browser runs.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

// (a string, not new URL(): under jsdom, URL is jsdom's class, which Node's helpers refuse)
const LIB = resolve(dirname(fileURLToPath(import.meta.url)), "../../../ActivityAssistant.Web/wwwroot/lib");
const read = (path) => readFileSync(resolve(LIB, path), "utf8");

export const WEB_JS = "../../../ActivityAssistant.Web/wwwroot/js/";

let loaded = false;
export function loadLibs() {
  if (loaded) return;
  loaded = true;
  // Run each library as a plain script (no module loader, so it attaches to window).
  new Function("module", "define", "exports", read("jquery/jquery.min.js"))(undefined, undefined, undefined);
  const jq = window.jQuery;
  new Function("module", "define", "exports", "jQuery", read("select2/select2.min.js"))(undefined, undefined, undefined, jq);
  new Function("module", "define", "exports", read("bootstrap/bootstrap.bundle.min.js"))(undefined, undefined, undefined);
  globalThis.jQuery = jq;
  globalThis.$ = jq;
}

const VIEWS = resolve(dirname(fileURLToPath(import.meta.url)), "../../../ActivityAssistant.Web/Views");

/**
 * The HTML of a Razor partial with its few Razor expressions replaced, so the tests run against
 * the real markup (an id renamed in the view fails here). `replace`: [[pattern, text], ...].
 */
export function viewHtml(path, replace = []) {
  let html = readFileSync(resolve(VIEWS, path), "utf8")
    .replace(/@\*[\s\S]*?\*@/g, "")
    .replace(/^@model .*$/m, "")
    .replace(/^@\{[\s\S]*?^\}/m, "");
  for (const [pattern, text] of replace) html = html.replace(pattern, text);
  const left = html.match(/@[\w({]/);
  if (left) throw new Error(`Razor left in ${path}: ${html.slice(left.index, left.index + 60)}`);
  return html;
}

/** Waits until `check()` stops throwing (or the time runs out). */
export async function until(check, ms = 1500) {
  const end = Date.now() + ms;
  for (;;) {
    try {
      return check();
    } catch (e) {
      if (Date.now() > end) throw e;
      await new Promise((r) => setTimeout(r, 10));
    }
  }
}
