"""
main.py
Entrypoint for the port-converter agent.
Discovers all *.xlsx files in the source/ directory, converts every sheet to
Markdown via Azure AI Foundry, and writes output files to output/.

Usage:
    python agent/main.py

Environment variables (see .env.example):
    AZURE_AI_FOUNDRY_ENDPOINT   — Foundry project models endpoint
    AZURE_AI_FOUNDRY_MODEL      — Model deployment name (e.g. gpt-4o)
    AZURE_AI_FOUNDRY_API_KEY    — Optional; omit to use DefaultAzureCredential
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from dotenv import load_dotenv

# Allow running from repo root or from agent/
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

load_dotenv(ROOT / ".env")

from converter import convert_sheet, _make_client  # noqa: E402 — after load_dotenv
from excel_to_html import workbook_to_html          # noqa: E402
from spinner import Spinner                         # noqa: E402


SOURCE_DIR = ROOT / "source"
OUTPUT_DIR = ROOT / "output"
HTML_DEBUG_DIR = ROOT / "output" / "html"


def main() -> None:
    xlsx_files = sorted(SOURCE_DIR.glob("*.xlsx"))
    if not xlsx_files:
        print(f"No .xlsx files found in {SOURCE_DIR}")
        sys.exit(1)

    print(f"port-converter — Azure AI Foundry Excel → Markdown")
    print(f"  Source : {SOURCE_DIR}")
    print(f"  Output : {OUTPUT_DIR}")
    print(f"  Files  : {len(xlsx_files)} xlsx file(s) found")

    print(f"\nInitialising Foundry client … ", end="", flush=True)
    with Spinner("Initialising Foundry client"):
        client = _make_client()
    print("Foundry client ready")

    total_sheets = 0
    total_start = time.monotonic()

    for xlsx_path in xlsx_files:
        print(f"\n{'─' * 60}")
        print(f"📂  {xlsx_path.name}")

        print(f"   Building HTML from Excel … ", end="", flush=True)
        t0 = time.monotonic()
        with Spinner("Reading Excel and building HTML"):
            sheets_html = workbook_to_html(xlsx_path)
        print(f"Done ({time.monotonic() - t0:.1f}s) — {len(sheets_html)} sheet(s)")

        # Save HTML chunks to output/html/<xlsx-stem>/<sheet>.html for inspection
        HTML_DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        xlsx_html_dir = HTML_DEBUG_DIR / xlsx_path.stem
        xlsx_html_dir.mkdir(parents=True, exist_ok=True)
        for sheet_name, chunks in sheets_html.items():
            safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in sheet_name).strip()
            combined = "\n\n".join(chunks)
            (xlsx_html_dir / f"{safe}.html").write_text(
                f"<!DOCTYPE html><html><body>{combined}</body></html>",
                encoding="utf-8",
            )
        print(f"   HTML files saved to {xlsx_html_dir.relative_to(ROOT)}/")

        for sheet_name, html_chunks in sheets_html.items():
            total_sheets += 1
            n = len(html_chunks)
            total_chars = sum(len(h) for h in html_chunks)
            print(f"\n   📄  Sheet: {sheet_name!r}")
            print(f"       Chunks : {n}  |  HTML size: {total_chars:,} chars")

            t1 = time.monotonic()
            out = convert_sheet(client, sheet_name, html_chunks, OUTPUT_DIR)
            elapsed = time.monotonic() - t1

            md_size = out.stat().st_size
            print(f"       Output : {out.relative_to(ROOT)}  ({md_size:,} bytes, {elapsed:.1f}s)")

    total_elapsed = time.monotonic() - total_start
    print(f"\n{'─' * 60}")
    print(f"✅  Done — {total_sheets} sheet(s) converted in {total_elapsed:.1f}s")
    print(f"   Markdown files written to {OUTPUT_DIR.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
