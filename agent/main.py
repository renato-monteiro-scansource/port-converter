"""
main.py
Entrypoint for the port-converter agent.
Discovers all *.xlsx files in the source/ directory, converts every sheet to
Markdown via Azure AI Foundry, and writes output files to output/.

Usage:
    python agent/main.py
    python agent/main.py --download-manuals   # download Fortinet hardware PDFs instead

Environment variables (see .env.example):
    AZURE_AI_FOUNDRY_ENDPOINT   — Foundry project models endpoint
    AZURE_AI_FOUNDRY_MODEL      — Model deployment name (e.g. gpt-4o)
    AZURE_AI_FOUNDRY_API_KEY    — Optional; omit to use DefaultAzureCredential
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

# Allow running from repo root or from agent/
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

load_dotenv(ROOT / ".env")

from converter import convert_sheet, convert_sheet_local, _make_client  # noqa: E402 -- after load_dotenv
from excel_to_html import workbook_to_html          # noqa: E402
from excel_to_json import workbook_sheets_to_json   # noqa: E402
from pdf_downloader import download_pdfs            # noqa: E402
from sheet_classifier import classify               # noqa: E402
from spinner import Spinner                         # noqa: E402


SOURCE_DIR = ROOT / "source"
OUTPUT_DIR = ROOT / "output"
HTML_DEBUG_DIR = ROOT / "output" / "html"


def main() -> None:
    parser = argparse.ArgumentParser(description="port-converter agent")
    parser.add_argument(
        "--download-manuals",
        action="store_true",
        help="Download all Fortinet hardware PDF manuals instead of converting xlsx files",
    )
    args = parser.parse_args()

    if args.download_manuals:
        from fortinet_manual_downloader import download_all_manuals  # lazy import
        print("Fortinet Hardware Manual Downloader")
        print(f"  Output : {OUTPUT_DIR / 'pdfs' / 'fortinet-manuals'}")
        print()
        download_all_manuals(OUTPUT_DIR)
        return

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

        # Classify all sheets first (cheap -- just reads sheetnames)
        import openpyxl, warnings
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
            _wb_peek = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
        all_sheet_names = _wb_peek.sheetnames
        _wb_peek.close()

        local_table_sheets = {n for n in all_sheet_names if classify(n) == "local_table"}
        text_only_sheets = {n for n in all_sheet_names if classify(n) == "ai_non_table"}

        # --- Direct Excel → CSV for LOCAL_TABLE sheets (no HTML, no AI) ---
        # Skip sheets whose CSV already exists in output/
        local_pending = set()
        for sn in local_table_sheets:
            safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in sn).strip()
            if (OUTPUT_DIR / f"{safe}.csv").exists():
                print(f"   ⏭   Sheet: {sn!r}  [local → CSV] — skipped (already exists)")
            else:
                local_pending.add(sn)

        if local_pending:
            print(f"   Converting {len(local_pending)} LOCAL_TABLE sheet(s) directly to CSV …", flush=True)
            with Spinner("Reading Excel for CSV conversion"):
                local_json_data = workbook_sheets_to_json(xlsx_path, local_pending)
            for sheet_name, records in local_json_data.items():
                total_sheets += 1
                print(f"\n   📄  Sheet: {sheet_name!r}  [local → CSV]")
                print(f"       Records: {len(records):,}")
                t1 = time.monotonic()
                out = convert_sheet_local(sheet_name, records, OUTPUT_DIR)
                elapsed = time.monotonic() - t1
                print(f"       Output : {out.relative_to(ROOT)}  ({out.stat().st_size:,} bytes, {elapsed:.1f}s)")

        # --- HTML pipeline for AI sheets (LOCAL_TABLE sheets are skipped) ---
        # Also skip AI sheets whose .md already exists in output/
        with Spinner("Reading Excel and building HTML"):
            sheets_html = workbook_to_html(
                xlsx_path,
                text_only_sheets=text_only_sheets,
                skip_sheets=local_table_sheets,
            )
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
            pipeline = classify(sheet_name)
            pipeline_label = {"ai_full": "AI full", "local_table": "local", "ai_non_table": "AI text-only"}[pipeline]
            print(f"\n   📄  Sheet: {sheet_name!r}  [{pipeline_label}]")
            print(f"       Chunks : {n}  |  HTML size: {total_chars:,} chars")

            t1 = time.monotonic()

            # Skip if .md already exists
            safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in sheet_name).strip()
            existing_md = OUTPUT_DIR / f"{safe}.md"
            if existing_md.exists():
                total_sheets += 1
                print(f"       Skipped — {existing_md.relative_to(ROOT)} already exists")
                out = existing_md
                elapsed = 0.0
            else:
                out = convert_sheet(client, sheet_name, html_chunks, OUTPUT_DIR, mode=pipeline)
                elapsed = time.monotonic() - t1

            md_size = out.stat().st_size
            print(f"       Output : {out.relative_to(ROOT)}  ({md_size:,} bytes, {elapsed:.1f}s)")

    total_elapsed = time.monotonic() - total_start
    print(f"\n{'─' * 60}")
    print(f"Done -- {total_sheets} sheet(s) converted in {total_elapsed:.1f}s")
    print(f"   Output written to {OUTPUT_DIR.relative_to(ROOT)}/")

    # --- Download PDFs from Ordering Guides (after all conversions) ---
    ordering_guides_md = OUTPUT_DIR / "Ordering Guides.md"
    if ordering_guides_md.exists():
        print(f"\n{'─' * 60}")
        print(f"📥  Downloading PDFs from Ordering Guides …")
        pdf_results = download_pdfs(ordering_guides_md, OUTPUT_DIR)
        if not pdf_results:
            print(f"   No PDF links found.")
        else:
            ok = sum(1 for _, _, s in pdf_results if s == "ok")
            skipped = sum(1 for _, _, s in pdf_results if "skipped" in s)
            fail = len(pdf_results) - ok - skipped
            print(f"   PDFs : {len(pdf_results)} found — {ok} downloaded, {skipped} cached, {fail} failed")
            for url, dest, status in sorted(pdf_results, key=lambda t: t[2]):
                icon = "✓" if status == "ok" else ("~" if "skipped" in status else "✗")
                name = dest.name if dest else url.split("/")[-1]
                print(f"     {icon}  {name}  [{status}]")


if __name__ == "__main__":
    main()
