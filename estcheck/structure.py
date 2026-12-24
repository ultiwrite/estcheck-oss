"""Readable-structure rendering and structure-aware association.

Two defects made live extraction weaker than the benchmark. First, a retained
excerpt that is truncated mid-`<script>` leaves JavaScript in the stored body,
so later extraction reads code and reports it as commercial prose. Second, a
price in a table row is separated from its unit and its header by markup that a
flat text reading destroys.

`render()` fixes the first: scripts and styles are removed before anything is
retained, and tags are turned into a small set of line and cell delimiters so
the coarse document structure survives. `blocks()` reads that rendering back
into headings, table headers, table rows, list items and paragraphs.

Association is deliberately narrow. A table cell inherits the header of its own
column; a list item inherits the heading of the section it sits in; a footnote
attaches only through an explicit numeric marker. Nothing is associated across
arbitrary distance, and every association records which components it joined so
a reader can check the join instead of trusting it.
"""

import html as html_mod
import re

RENDER_VERSION = "estcheck-structure-1"

MAX_LINE_CHARS = 400
MAX_BLOCKS = 4000

_BLOCK_TAG = re.compile(r"<\s*(?:/)?\s*(?:p|div|br|li|tr|h[1-6]|section|article|ul|ol|table"
                        r"|thead|tbody|dl|dt|dd|blockquote|header|footer|nav|main|aside)\b[^>]*>",
                        re.I)
_CELL_TAG = re.compile(r"<\s*(?:/)?\s*(?:td|th)\b[^>]*>", re.I)
_HEADING_TAG = re.compile(r"<\s*h([1-6])\b[^>]*>", re.I)
_LIST_TAG = re.compile(r"<\s*li\b[^>]*>", re.I)
_SCRIPT = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.S | re.I)
_STYLE = re.compile(r"<style\b[^>]*>.*?</style\s*>", re.S | re.I)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_UNCLOSED_SCRIPT = re.compile(r"<(script|style)\b[^>]*>.*\Z", re.S | re.I)
_TAIL_CLOSE = re.compile(r"^\s*</(script|style)\s*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\u00a0]+")
_TRACKING = re.compile(r"[?&](utm_[a-z]+|gclid|fbclid|mc_[a-z]+|ref|source)=[^&\s\"']*", re.I)
_FOOTNOTE_MARK = re.compile(r"\[\s*(\d{1,2})\s*\]|\((\d{1,2})\)\s*$")
_FOOTNOTE_LINE = re.compile(r"^\s*(?:[-*\u2022]\s*)?\[\s*(\d{1,2})\s*\]\s*(.{3,240})$")

HEADING = "heading"
TABLE_HEADER = "table_header"
TABLE_ROW = "table_row"
LIST_ITEM = "list_item"
PARAGRAPH = "paragraph"
FOOTNOTE = "footnote"

_CODE_HINT = re.compile(r"function\s*\(|\bvar\s+\w+\s*=|\bnew\s+Date\b|=>|\bprototype\b"
                        r"|\bwindow\.\w+|\bdocument\.\w+|\bthis\.[a-z]|==|!function"
                        r"|^\s*[a-z_][a-z0-9_]{2,}\s*=\s*['\"]"
                        r"|^\s*[a-z_][a-z0-9_]{2,}\s*=\s*-?\d+\s*[,;]?\s*$"
                        r"|[{}];?\s*$")


def looks_like_code(text):
    """True when a line is page code or serialized data rather than wording."""
    if _CODE_HINT.search(text):
        return True
    if not text:
        return False
    code_chars = sum(text.count(char) for char in "{}[]=<>\\$")
    if code_chars >= 6 and code_chars / max(len(text), 1) > 0.02:
        return True
    return False


def render(content):
    """Turn markup into a readable, structure-preserving text rendering.

    Scripts and styles are removed even when the excerpt was truncated inside
    one, because that truncation is an artefact of retention rather than a
    property of the source.
    """
    if not content:
        return ""
    text = str(content)
    text = _COMMENT.sub(" ", text)
    text = _SCRIPT.sub(" ", text)
    text = _STYLE.sub(" ", text)
    match = _UNCLOSED_SCRIPT.search(text)
    if match:
        text = text[:match.start()] + " " + _TAIL_CLOSE.sub(" ", text[match.start():])
        text = _TAIL_CLOSE.sub(" ", text)
    text = _TAIL_CLOSE.sub(" ", text)
    text = _HEADING_TAG.sub("\n@@H ", text)
    text = _CELL_TAG.sub(" | ", text)
    text = _LIST_TAG.sub("\n- ", text)
    text = _BLOCK_TAG.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = html_mod.unescape(text)
    text = _TRACKING.sub("", text)
    lines = []
    for raw in text.splitlines():
        line = _WS.sub(" ", raw).strip()
        line = re.sub(r"^(?:\|\s*)+", "", line)
        line = re.sub(r"(?:\s*\|)+$", "", line)
        line = re.sub(r"(\s*\|\s*){2,}", " | ", line)
        if not line:
            continue
        if looks_like_code(line):
            continue
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS]
        lines.append(line)
        if len(lines) >= MAX_BLOCKS:
            break
    return "\n".join(lines)


def blocks(rendered):
    """Read a rendering back into typed blocks with section context."""
    out = []
    section = []
    previous_was_row = False
    for raw in (rendered or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("@@H "):
            title = line[4:].strip()
            if not title:
                continue
            section = [title]
            out.append({"kind": HEADING, "text": title, "depth": 1,
                        "section": list(section)})
            previous_was_row = False
            continue
        footnote = _FOOTNOTE_LINE.match(line)
        if footnote:
            out.append({"kind": FOOTNOTE, "text": footnote.group(2).strip(),
                        "marker": footnote.group(1), "section": list(section)})
            previous_was_row = False
            continue
        if " | " in line:
            cells = [cell.strip() for cell in re.split(r"\s*\|\s*", line)]
            cells = [cell for cell in cells if cell]
            if len(cells) >= 2:
                kind = TABLE_HEADER if (not previous_was_row and _looks_like_header(cells)) \
                    else TABLE_ROW
                out.append({"kind": kind, "text": line, "cells": cells,
                            "section": list(section)})
                previous_was_row = kind == TABLE_ROW
                continue
        if line.startswith("- "):
            out.append({"kind": LIST_ITEM, "text": line[2:].strip(),
                        "section": list(section)})
            previous_was_row = False
            continue
        out.append({"kind": PARAGRAPH, "text": line, "section": list(section)})
        previous_was_row = False
    return out


_HEADER_WORDS = re.compile(r"\b(?:plan|tier|price|cost|fee|per|month|year|annual|seats?"
                           r"|users?|features?|product|service|term|limit|rate|amount"
                           r"|description|name|includes?|notes?|region|country|currency)\b", re.I)


def _looks_like_header(cells):
    if len(cells) < 2:
        return False
    if any(cell[:1].isdigit() for cell in cells):
        return False
    if any("$" in cell or "€" in cell or "£" in cell for cell in cells):
        return False
    headerish = sum(1 for cell in cells if _HEADER_WORDS.search(cell))
    return headerish >= max(1, len(cells) - 1)


def header_map(header_cells, row_cells):
    """Bind a row's cells to the header of their own column, positionally only."""
    bound = {}
    for index, cell in enumerate(row_cells):
        if index < len(header_cells):
            bound[header_cells[index]] = cell
        else:
            bound[f"column_{index + 1}"] = cell
    return bound


def footnote_markers(text):
    marks = []
    for match in _FOOTNOTE_MARK.finditer(text or ""):
        marker = match.group(1) or match.group(2)
        if marker and marker not in marks:
            marks.append(marker)
    return marks


def association_note(kind, components):
    joined = "; ".join(str(part)[:80] for part in components if part)
    return (f"structural association ({kind}) joined: {joined}")


def geography_from_section(section):
    """Jurisdiction stated in a heading, e.g. 'Pricing — United States'."""
    from .propositions import _geography

    found = []
    for title in section or []:
        for code in _geography(title):
            if code not in found:
                found.append(code)
    return found
