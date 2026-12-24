"""Sanitising of model-written Notes HTML.

The model writes notes as simple HTML. Only a small set of formatting tags reaches the
rich-text editor; attributes, scripts and anything else are dropped. Plain text (no tags)
is turned into paragraphs and bullet lists.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

ALLOWED = {"p", "br", "strong", "b", "em", "i", "u", "s", "ul", "ol", "li", "h3", "h4", "blockquote"}
VOID = {"br"}
DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "template"}


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag in DROP_CONTENT:
            self.skip_depth += 1
            return
        if self.skip_depth or tag not in ALLOWED:
            return
        self.out.append(f"<{tag}>")
        if tag not in VOID:
            self.open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in DROP_CONTENT:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth or tag not in ALLOWED or tag in VOID or tag not in self.open:
            return
        while self.open:
            t = self.open.pop()
            self.out.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        while self.open:
            self.out.append(f"</{self.open.pop()}>")
        return "".join(self.out).strip()


def _plain_to_html(text: str) -> str:
    blocks: list[str] = []
    items: list[str] = []
    para: list[str] = []

    def flush_para() -> None:
        if para:
            blocks.append("<p>" + html.escape(" ".join(para), quote=False) + "</p>")
            para.clear()

    def flush_list() -> None:
        if items:
            blocks.append("<ul>" + "".join(f"<li>{html.escape(i, quote=False)}</li>" for i in items) + "</ul>")
            items.clear()

    for raw in text.splitlines():
        line = raw.strip()
        bullet = re.match(r"^(?:[-*\u2022]|\d+[.)])\s+(.*)", line)
        if bullet:
            flush_para()
            items.append(bullet[1])
        elif not line:
            flush_para()
            flush_list()
        else:
            flush_list()
            para.append(line)
    flush_para()
    flush_list()
    return "".join(blocks)


def sanitize_notes(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if not re.search(r"<[a-zA-Z/][^>]*>", value):
        return _plain_to_html(value)
    parser = _Sanitizer()
    parser.feed(value)
    parser.close()
    return parser.result()
