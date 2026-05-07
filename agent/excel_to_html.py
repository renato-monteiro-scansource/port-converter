"""
excel_to_html.py
Converts each sheet of an Excel workbook into an HTML string that faithfully
preserves the 2-D layout, merged cells (rowspan/colspan), and bold formatting.
The resulting HTML is then passed to an AI model for Markdown conversion.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


def _build_merge_map(ws) -> dict[tuple[int, int], tuple[int, int, int, int]]:
    """
    Return a dict mapping each cell (row, col) that is the top-left of a
    merged range to (min_row, min_col, max_row, max_col).
    Cells that are *covered* (not the top-left) map to None so they can be skipped.
    """
    merge_map: dict[tuple[int, int], tuple[int, int, int, int] | None] = {}
    for merged_range in ws.merged_cells.ranges:
        min_row = merged_range.min_row
        min_col = merged_range.min_col
        max_row = merged_range.max_row
        max_col = merged_range.max_col
        for r in range(min_row, max_row + 1):
            for c in range(min_col, max_col + 1):
                if r == min_row and c == min_col:
                    merge_map[(r, c)] = (min_row, min_col, max_row, max_col)
                else:
                    merge_map[(r, c)] = None  # covered — skip when building HTML
    return merge_map


def _cell_value_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Maximum rows per HTML chunk sent to the model.  Keeps token usage well
# below the 272 k-token context window for wide pricing sheets.
CHUNK_SIZE = 200


def _rows_to_html(rows: list, merge_map: dict, max_col: int) -> str:
    """Render a list of openpyxl row tuples into a complete HTML table string."""
    lines: list[str] = ["<table>"]

    for row in rows:
        row_cells = list(row)
        if not row_cells:
            continue

        first_cell = row_cells[0]
        row_idx = first_cell.row

        # Skip rows where every cell is empty and none are part of a merge.
        # This dramatically reduces HTML size for sparse pricing sheets.
        row_has_value = any(c.value is not None for c in row_cells)
        row_in_merge = any((row_idx, c.column) in merge_map for c in row_cells)
        if not row_has_value and not row_in_merge:
            continue
        merge_info = merge_map.get((row_idx, first_cell.column))
        is_full_width_merge = (
            merge_info is not None
            and merge_info[2] == row_idx
            and merge_info[1] == 1
            and merge_info[3] == max_col
        )

        lines.append("<tr>")
        for cell in row_cells:
            r, c = cell.row, cell.column
            coord = (r, c)

            if coord in merge_map and merge_map[coord] is None:
                continue

            value = _cell_value_str(cell.value)
            is_bold = cell.font and cell.font.bold

            # Preserve hyperlinks stored in cell.hyperlink (separate from cell.value)
            hyperlink = cell.hyperlink
            href = None
            if hyperlink is not None:
                target = getattr(hyperlink, "target", None) or str(hyperlink)
                if target:
                    href = target.replace("&", "&amp;").replace('"', "&quot;")

            if href and value:
                inner = f'<a href="{href}">{value}</a>'
            elif href:
                inner = f'<a href="{href}">{href}</a>'
            else:
                inner = value

            content = f"<strong>{inner}</strong>" if is_bold else inner

            attrs = ""
            if coord in merge_map and merge_map[coord] is not None:
                min_r, min_c, max_r, max_c = merge_map[coord]
                colspan = max_c - min_c + 1
                rowspan = max_r - r + 1
                if colspan > 1:
                    attrs += f' colspan="{colspan}"'
                if rowspan > 1:
                    attrs += f' rowspan="{rowspan}"'

            if is_full_width_merge and value:
                content = f"<p>{content}</p>"

            lines.append(f"<td{attrs}>{content}</td>")

        lines.append("</tr>")

    lines.append("</table>")
    return "".join(lines)  # compact: no newlines or indentation


def sheet_to_html_chunks(ws, chunk_size: int = CHUNK_SIZE) -> list[str]:
    """Split a worksheet into HTML table chunks of at most chunk_size rows each."""
    merge_map = _build_merge_map(ws)
    max_col = ws.max_column or 1
    all_rows = list(ws.iter_rows())
    chunks: list[str] = []
    for i in range(0, len(all_rows), chunk_size):
        chunk = all_rows[i : i + chunk_size]
        chunks.append(_rows_to_html(chunk, merge_map, max_col))
    return chunks or ["<table></table>"]


def workbook_to_html(path: Path) -> dict[str, list[str]]:
    """
    Open an Excel workbook and return a dict mapping each sheet name to a list
    of HTML chunk strings (one per CHUNK_SIZE rows).  Multiple chunks are used
    for large sheets to stay within model token limits.
    """
    # read_only=False is required to access ws.merged_cells
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        wb = load_workbook(path, data_only=True, read_only=False)
    result: dict[str, str] = {}
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        result[sheet_name] = sheet_to_html_chunks(ws)
    wb.close()
    return result
