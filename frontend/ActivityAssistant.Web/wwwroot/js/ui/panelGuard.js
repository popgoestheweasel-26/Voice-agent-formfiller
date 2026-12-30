/**
 * Keeps a screen that fails to start from breaking the rest of the page. For the Meeting notes
 * screen this matters most: a recording runs on its own and carries on, so the user must still
 * see that and be able to end it.
 */
import { h, render } from "../core/dom.js";
import { endMeeting, isRecording } from "../meeting/meetingRecorder.js";

/** Draws the "could not be shown" notice in `root`, with "Show it again" (runs `retry`). */
export function showPanelError(root, error, retry, { replace = true } = {}) {
  const recording = isRecording();
  const notice = h("div", { class: "aa-banner aa-banner-warning aa-panel-error", role: "alert" },
    h("div", {},
      h("p", { class: "mb-1 fw-semibold" }, `This part of the screen could not be shown${recording ? ", but the recording is still running" : ""}.`),
      h("p", { class: "mb-2 small" }, error instanceof Error ? error.message : String(error)),
      h("div", { class: "d-flex flex-wrap gap-2" },
        retry ? h("button", { type: "button", class: "btn btn-dark btn-sm", onclick: () => { notice.remove(); void guarded(root, retry, { replace }); } }, "Show it again") : null,
        recording ? h("button", { type: "button", class: "btn btn-light btn-sm", onclick: () => endMeeting() }, "End meeting & summarise") : null)));
  if (replace) render(root, notice);
  else root.prepend(notice);
  return notice;
}

/** Runs `start(root)` (sync or async); if it fails, shows the notice instead of breaking the page. */
export async function guarded(root, start, options = {}) {
  try {
    return await start(root);
  } catch (e) {
    console.error(e);
    showPanelError(root, e, options.retry === false ? null : start, options);
    return null;
  }
}
