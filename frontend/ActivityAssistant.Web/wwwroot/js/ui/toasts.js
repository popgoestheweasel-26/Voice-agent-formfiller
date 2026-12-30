/** Short notices in the top right corner, drawn from the UI store's toast list. */
import { watch } from "../core/store.js";
import { h, icon, render } from "../core/dom.js";
import { useUiStore } from "../state/uiStore.js";

const ICON = { voice: "stars", info: "info-circle", warning: "exclamation-triangle", error: "x-circle", success: "check-circle" };

export function initToasts(root = document.getElementById("toasts")) {
  if (!root) return () => {};
  return watch(useUiStore, (s) => s.toasts, (toasts) => {
    render(root, toasts.map((t) =>
      h("div", { class: `aa-toast aa-toast-${t.tone}`, role: t.tone === "error" ? "alert" : "status" },
        icon(ICON[t.tone] ?? "info-circle"),
        h("span", {}, t.message),
        h("button", { type: "button", "aria-label": "Dismiss", onclick: () => useUiStore.getState().dismissToast(t.id) }, icon("x")),
      )));
  });
}
