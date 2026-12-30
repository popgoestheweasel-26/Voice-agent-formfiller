/**
 * The Notes editor: a rich-text area with a toolbar (undo/redo, bold, italic, underline,
 * strikethrough, lists, alignment, link, clear formatting).
 *
 * Everything that enters it (typed, pasted from Word, or written by the assistant) is cleaned
 * to a small set of tags, so no script, style or event handler can get into the notes.
 */
import { h, icon } from "../core/dom.js";

const ALLOWED = new Set(["P", "BR", "B", "STRONG", "I", "EM", "U", "S", "STRIKE", "DEL", "UL", "OL", "LI",
  "H3", "H4", "BLOCKQUOTE", "A", "SPAN", "DIV"]);
const RENAME = { DIV: "p", H1: "h3", H2: "h3", H5: "h4", H6: "h4" };
const DROP_WITH_CONTENT = new Set(["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "TEMPLATE", "HEAD", "META", "LINK", "SVG", "MATH", "NOSCRIPT"]);
const ALIGN = /text-align:\s*(left|center|right|justify)/i;

/** Keeps only safe formatting: allowed tags, http(s)/mailto links and text alignment. */
export function sanitizeHtml(html) {
  const doc = new DOMParser().parseFromString(`<body>${html ?? ""}</body>`, "text/html");
  const clean = (node, into) => {
    for (const child of [...node.childNodes]) {
      if (child.nodeType === Node.TEXT_NODE) {
        into.append(doc.createTextNode(child.textContent));
        continue;
      }
      if (child.nodeType !== Node.ELEMENT_NODE) continue;
      const tag = child.tagName;
      if (DROP_WITH_CONTENT.has(tag)) continue;
      const name = RENAME[tag] ?? (ALLOWED.has(tag) ? tag.toLowerCase() : null);
      if (!name || name === "span") {   // unknown wrappers (Word's spans, fonts...): keep their content
        clean(child, into);
        continue;
      }
      const out = doc.createElement(name);
      if (name === "a") {
        const href = child.getAttribute("href") ?? "";
        if (/^(https?:|mailto:)/i.test(href.trim())) {
          out.setAttribute("href", href.trim());
          out.setAttribute("target", "_blank");
          out.setAttribute("rel", "noopener noreferrer");
        }
      }
      const align = (child.getAttribute("style") ?? "").match(ALIGN) ?? [null, child.getAttribute("align")];
      if (align[1] && ["p", "h3", "h4", "li"].includes(name)) out.style.textAlign = align[1].toLowerCase();
      clean(child, out);
      into.append(out);
    }
  };
  const result = doc.createElement("div");
  clean(doc.body, result);
  return result.innerHTML;
}

/** Plain text of the editor is empty (only blank paragraphs or line breaks). */
export function isEmptyHtml(html) {
  return !String(html ?? "").replace(/<[^>]*>/g, "").replace(/&nbsp;|\s/g, "");
}

const TOOLS = [
  [["Undo", "arrow-counterclockwise", "undo"], ["Redo", "arrow-clockwise", "redo"]],
  [["Bold", "type-bold", "bold"], ["Italic", "type-italic", "italic"], ["Underline", "type-underline", "underline"], ["Strikethrough", "type-strikethrough", "strikeThrough"]],
  [["Bulleted list", "list-ul", "insertUnorderedList"], ["Numbered list", "list-ol", "insertOrderedList"]],
  [["Align left", "text-left", "justifyLeft"], ["Align center", "text-center", "justifyCenter"], ["Align right", "text-right", "justifyRight"]],
  [["Link", "link-45deg", "link"], ["Clear formatting", "eraser", "clear"]],
];
const STATEFUL = new Set(["bold", "italic", "underline", "strikeThrough", "insertUnorderedList", "insertOrderedList"]);

/**
 * createNotesEditor(container, { placeholder, onChange(html) }) -> { setHtml(html), getHtml(), focus() }
 * onChange is called for the user's edits only, never for setHtml.
 */
export function createNotesEditor(container, { placeholder = "", onChange = () => {} } = {}) {
  const content = h("div", {
    class: "aa-editor-content",
    contenteditable: "true",
    role: "textbox",
    "aria-multiline": "true",
    "aria-label": "Notes",
    "data-placeholder": placeholder,
    spellcheck: "true",
  });
  const buttons = [];
  const toolbar = h("div", { class: "aa-editor-toolbar", role: "toolbar", "aria-label": "Formatting" },
    TOOLS.map((group, gi) => [
      gi ? h("span", { class: "aa-editor-sep", "aria-hidden": "true" }) : null,
      group.map(([title, ico, cmd]) => {
        const b = h("button", {
          type: "button",
          class: "aa-editor-btn",
          title,
          "aria-label": title,
          "aria-pressed": STATEFUL.has(cmd) ? "false" : undefined,
          onmousedown: (e) => e.preventDefault(),   // keep the selection in the text
          onclick: () => run(cmd),
        }, icon(ico));
        b.dataset.cmd = cmd;
        buttons.push(b);
        return b;
      }),
    ]));
  container.replaceChildren(toolbar, content);

  let lastHtml = "";
  const getHtml = () => (isEmptyHtml(content.innerHTML) ? "" : content.innerHTML);
  const changed = () => {
    const html = getHtml();
    if (html === lastHtml) return;
    lastHtml = html;
    content.classList.toggle("is-empty", html === "");
    onChange(html);
  };

  function run(cmd) {
    content.focus();
    if (cmd === "link") {
      const current = window.getSelection()?.anchorNode?.parentElement?.closest("a")?.getAttribute("href");
      const url = window.prompt("Link URL", current ?? "https://");
      if (url === null) return;
      if (url === "") document.execCommand("unlink");
      else if (/^(https?:|mailto:)/i.test(url.trim())) document.execCommand("createLink", false, url.trim());
    } else if (cmd === "clear") {
      document.execCommand("removeFormat");
      document.execCommand("formatBlock", false, "p");
    } else {
      document.execCommand(cmd);
    }
    // Links made by the browser get the same safe attributes as everything else.
    for (const a of content.querySelectorAll("a")) {
      a.setAttribute("target", "_blank");
      a.setAttribute("rel", "noopener noreferrer");
    }
    changed();
    updateButtons();
  }

  function updateButtons() {
    for (const b of buttons) {
      if (!STATEFUL.has(b.dataset.cmd)) continue;
      let on = false;
      try { on = document.queryCommandState(b.dataset.cmd); } catch { /* not supported */ }
      b.setAttribute("aria-pressed", String(on));
      b.classList.toggle("active", on);
    }
  }

  content.addEventListener("input", changed);
  content.addEventListener("keyup", updateButtons);
  content.addEventListener("mouseup", updateButtons);
  content.addEventListener("paste", (e) => {
    const data = e.clipboardData;
    if (!data) return;
    e.preventDefault();
    const html = data.getData("text/html");
    if (html) document.execCommand("insertHTML", false, sanitizeHtml(html));
    else document.execCommand("insertText", false, data.getData("text/plain"));
    changed();
  });
  content.addEventListener("drop", (e) => e.preventDefault());   // dropped files or markup: not into the notes
  try { document.execCommand("defaultParagraphSeparator", false, "p"); } catch { /* older browsers */ }

  function setHtml(html) {
    const clean = sanitizeHtml(html ?? "");
    if (clean === content.innerHTML) return;
    content.innerHTML = clean;
    lastHtml = getHtml();
    content.classList.toggle("is-empty", lastHtml === "");
  }

  content.classList.add("is-empty");
  return { setHtml, getHtml, focus: () => content.focus(), element: content };
}
