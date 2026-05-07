"""
excel_to_json.py
Direct Excel → list[dict] converter for LOCAL_TABLE sheets (DataSet, Changes).
Bypasses the HTML intermediate representation entirely: reads openpyxl rows
directly, auto-detects the header row, and returns clean list[dict] records.

Header detection: the row with the most non-empty cells is used as the header.
This reliably skips title/date/address junk rows at the top of Fortinet price
sheets, which always have far fewer populated cells than the true header row.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


def _cell_str(value: Any) -> str:
    """Convert an openpyxl cell value to a clean string."""
    if value is None:
        return ""
    return str(value).replace("_x000D_", " ").strip()


def sheet_to_records(ws) -> list[dict]:
    """
    Convert an openpyxl worksheet to a list of dicts.

    - Header row = the row with the most non-empty cells.
    - All rows before the header are discarded (title/date/address junk).
    - Completely empty rows after the header are also discarded.
    - Trailing empty header columns are trimmed so keys are meaningful.
    """
    rows: list[list[str]] = []
    for row in ws.iter_rows(values_only=True):
        cells = [_cell_str(v) for v in row]
        rows.append(cells)

    if not rows:
        return []

    # Header row = row with the most non-empty cells
    header_idx = max(range(len(rows)), key=lambda i: sum(1 for c in rows[i] if c))
    headers = list(rows[header_idx])

    # Trim trailing empty header columns
    while headers and not headers[-1]:
        headers.pop()

    if not headers:
        return []

    col_count = len(headers)
    records: list[dict] = []
    for row in rows[header_idx + 1 :]:
        padded = (row + [""] * col_count)[:col_count]
        if not any(padded):
            continue  # skip fully empty rows
        records.append(dict(zip(headers, padded)))

    return records


def workbook_sheets_to_json(
    path: Path,
    sheet_names: set[str],
) -> dict[str, list[dict]]:
    """
    Open an Excel workbook and convert the specified sheets directly to
    list[dict] records, bypassing the HTML intermediate step.

    Args:
        path:         Path to the .xlsx file.
        sheet_names:  Set of sheet names to convert (e.g. {"DataSet", "Changes"}).

    Returns:
        Dict mapping sheet_name -> list[dict].
    """
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        wb = load_workbook(path, data_only=True, read_only=False)
    result: dict[str, list[dict]] = {}
    for sheet_name in sheet_names:
        if sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            result[sheet_name] = sheet_to_records(ws)
    wb.close()
    return result
