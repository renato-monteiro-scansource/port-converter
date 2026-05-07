"""
html_to_md.py
Local (no-AI) converter: turns HTML table chunks from excel_to_html into
GitHub-flavoured Markdown tables.  Uses stdlib html.parser -- no new deps.

Used for LOCAL_TABLE sheets (DataSet, Changes) where the content is a
strict data grid and AI conversion is not needed.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Optional


class _TableParser(HTMLParser):
    """Pull rows/cells out of an HTML <table> produced by excel_to_html."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._current_row: Optional[list[str]] = None
        self._current_cell: Optional[list[str]] = None
        self._current_href: Optional[str] = None
        self._current_colspan: int = 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attr = dict(attrs)
        if tag == "tr":
            self._current_row = []
        elif tag == "td":
            self._current_cell = []
            try:
                self._current_colspan = int(attr.get("colspan") or 1)
            except ValueError:
                self._current_colspan = 1
        elif tag == "a":
            self._current_href = attr.get("href")

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._current_cell is not None and self._current_row is not None:
            cell_text = "".join(self._current_cell).strip()
            # Replace pipe chars to avoid breaking Markdown table syntax
            cell_text = cell_text.replace("|", "/")
            self._current_row.append(cell_text)
            # Pad extra columns for colspan > 1
            for _ in range(self._current_colspan - 1):
                self._current_row.append("")
            self._current_cell = None
            self._current_colspan = 1
            self._current_href = None
        elif tag == "tr" and self._current_row is not None:
            if any(c.strip() for c in self._current_row):
                self.rows.append(self._current_row)
            self._current_row = None

    def handle_data(self, data: str) -> None:
        if self._current_cell is not None:
            text = data.strip()
            if text:
                if self._current_href:
                    self._current_cell.append(f"[{text}]({self._current_href})")
                    self._current_href = None
                else:
                    self._current_cell.append(text)


def _parse_chunk(html: str) -> list[list[str]]:
    parser = _TableParser()
    parser.feed(html)
    return parser.rows


def _rows_to_md_table(rows: list[list[str]]) -> str:
    """Render a list of row-lists as a Markdown table."""
    if not rows:
        return ""

    # Normalise all rows to the same column count
    col_count = max(len(r) for r in rows)
    padded = [r + [""] * (col_count - len(r)) for r in rows]

    lines: list[str] = []
    for i, row in enumerate(padded):
        lines.append("| " + " | ".join(row) + " |")
        if i == 0:
            lines.append("| " + " | ".join(["---"] * col_count) + " |")
    return "\n".join(lines)


def html_chunks_to_markdown(sheet_name: str, chunks: list[str]) -> str:
    """
    Convert a list of HTML chunk strings into a Markdown table string.
    """
    all_rows: list[list[str]] = []
    for chunk in chunks:
        all_rows.extend(_parse_chunk(chunk))
    md_table = _rows_to_md_table(all_rows)
    return f"# {sheet_name}\n\n{md_table}"


def html_chunks_to_records(chunks: list[str]) -> list[dict]:
    """
    Convert a list of HTML chunk strings into a list of dicts, using the
    first non-empty row as the header (column names).

    Returns:
        List of dicts, one per data row.  Empty trailing values are kept so
        every record has the same keys.
    """
    all_rows: list[list[str]] = []
    for chunk in chunks:
        all_rows.extend(_parse_chunk(chunk))

    if not all_rows:
        return []

    # First row is the header
    headers = all_rows[0]
    col_count = len(headers)

    records: list[dict] = []
    for row in all_rows[1:]:
        # Pad or trim row to header width
        padded = (row + [""] * col_count)[:col_count]
        records.append(dict(zip(headers, padded)))

    return records

