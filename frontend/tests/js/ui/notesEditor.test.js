// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { createNotesEditor, isEmptyHtml, sanitizeHtml } from "../../../ActivityAssistant.Web/wwwroot/js/ui/notesEditor.js";

describe("sanitizeHtml", () => {
  it("drops scripts, styles, event handlers and unsafe links", () => {
    const out = sanitizeHtml('<p onclick="x()">Hi<script>alert(1)</script><style>p{}</style></p><a href="javascript:alert(1)">bad</a><img src=x onerror=alert(1)>');
    expect(out).toBe("<p>Hi</p><a>bad</a>");
  });

  it("keeps simple formatting, lists, alignment and safe links", () => {
    const out = sanitizeHtml('<p style="text-align:center;color:red"><b>Bold</b> <i>it</i></p><ul><li>One</li></ul><a href="https://example.com">x</a>');
    expect(out).toBe('<p style="text-align: center;"><b>Bold</b> <i>it</i></p><ul><li>One</li></ul><a href="https://example.com" target="_blank" rel="noopener noreferrer">x</a>');
  });

  it("unwraps Word's spans and fonts, and turns divs and big headings into paragraphs and h3", () => {
    expect(sanitizeHtml('<div><span style="font-family:Calibri"><font>Text</font></span></div><h1>Title</h1>'))
      .toBe("<p>Text</p><h3>Title</h3>");
  });
});

describe("isEmptyHtml", () => {
  it("treats blank paragraphs as empty", () => {
    expect(isEmptyHtml("<p><br></p><p>&nbsp;</p>")).toBe(true);
    expect(isEmptyHtml("<p>x</p>")).toBe(false);
    expect(isEmptyHtml(null)).toBe(true);
  });
});

describe("createNotesEditor", () => {
  it("shows cleaned HTML set by the assistant without reporting it as an edit", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const onChange = vi.fn();
    const editor = createNotesEditor(host, { placeholder: "Type", onChange });
    editor.setHtml("<p>Met <b>Rahul</b></p><script>x</script>");
    expect(editor.getHtml()).toBe("<p>Met <b>Rahul</b></p>");
    expect(onChange).not.toHaveBeenCalled();
    expect(host.querySelector("[contenteditable=true]")).not.toBeNull();
  });

  it("reports what the user types", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const onChange = vi.fn();
    const editor = createNotesEditor(host, { onChange });
    const area = host.querySelector("[contenteditable=true]");
    area.innerHTML = "<p>typed</p>";
    area.dispatchEvent(new Event("input", { bubbles: true }));
    expect(onChange).toHaveBeenLastCalledWith("<p>typed</p>");
    expect(editor.getHtml()).toBe("<p>typed</p>");
  });
});
