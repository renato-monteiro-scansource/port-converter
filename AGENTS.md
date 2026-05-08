# port-converter — Agent Instructions

## Project Overview

`port-converter` is a Python agent that converts ScanSource pricing Excel files (`.xlsx`) in `source/` into Markdown files (one per tab) written to `output/`. It uses Azure AI Foundry (GPT-4o) for intelligent conversion via an HTML intermediate representation that preserves merged cells and mixed text/table layouts.

## Setup

```sh
cd agent
pip install -r requirements.txt

# One-time: install Playwright's Chromium (required for hardware manual downloader)
playwright install chromium

# Copy and fill in your Foundry credentials
cp .env.example .env
# Set AZURE_AI_FOUNDRY_ENDPOINT and AZURE_AI_FOUNDRY_MODEL in .env
# Omit AZURE_AI_FOUNDRY_API_KEY to use DefaultAzureCredential (az login)
```

## Run

```sh
python agent/main.py
```

Output files are written to `output/<sheet-name>.md` — one per Excel tab.

## Fortinet Hardware Manual Downloader

Downloads all Fortinet hardware PDF manuals (Quick Start Guides, Install Guides, etc.)
from `docs.fortinet.com` into `output/pdfs/fortinet-manuals/`. Runs on-demand — separate
from the xlsx conversion pipeline. No Azure AI Foundry credentials required.

**Setup (one-time):**
```sh
pip install -r agent/requirements.txt
playwright install chromium
```

**Run (standalone script):**
```sh
python agent/download_manuals.py
```

**Run (via main.py flag):**
```sh
python agent/main.py --download-manuals
```

**Debug (VS Code):** Press **F5** → select **Download Fortinet Manuals**.

**Pipeline:**
```
docs.fortinet.com/document_hardware_1.xml.gz
  └─ fetch_hardware_urls()        gzip sitemap → list of hardware-guide page URLs
  └─ scrape_pdf_links()           Playwright headless Chromium → PDF URL per page
  └─ _download_one()              urllib parallel download (8 workers, skip-if-exists)
  └─ output/pdfs/fortinet-manuals/<filename>.pdf
```

**Agent files:**
```
agent/
  fortinet_manual_downloader.py   # Core module: sitemap fetch, Playwright scraper, downloader
  download_manuals.py             # Standalone entry point (no Foundry credentials needed)
```

## Debug (VS Code)

Press **F5** → select:
- **Run port-converter agent** — xlsx → Markdown conversion pipeline
- **Download Fortinet Manuals** — on-demand hardware PDF downloader

## Project Structure

```
source/         # Input Excel price-list files — READ ONLY, never modified
output/         # Generated .md files — gitignored
  pdfs/
    fortinet-manuals/   # Hardware PDF manuals downloaded by download_manuals.py
agent/
  main.py                       # Entrypoint: globs source/*.xlsx, runs full pipeline
  excel_to_html.py              # openpyxl → HTML with rowspan/colspan for merged cells
  converter.py                  # HTML → Markdown via Azure AI Foundry ChatCompletionsClient
  fortinet_manual_downloader.py # Sitemap fetch, Playwright scraper, parallel PDF downloader
  download_manuals.py           # Standalone entry point for hardware manual downloader
  requirements.txt
.env.example    # Foundry credential template
.vscode/
  launch.json   # F5 debug configs
```

## Conversion Pipeline

```
source/*.xlsx
  └─ excel_to_html.py   reads sheets, expands merged cells into rowspan/colspan HTML
  └─ converter.py       sends HTML to Foundry model (GPT-4o), receives Markdown
  └─ output/<tab>.md
```

## Conventions

- `source/` files are **read-only** — never modify them
- Excel files follow the naming pattern `<Year>Q<Quarter> <description>_<region>_<status>_EFF <date>.xlsx`
- Merged cells that span the full row width become `##` headings in Markdown; data grids become Markdown tables
- `output/` is gitignored — generated artifacts, not source

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `AZURE_AI_FOUNDRY_ENDPOINT` | Yes | Foundry project models endpoint URL |
| `AZURE_AI_FOUNDRY_MODEL` | Yes | Model deployment name (e.g. `gpt-4o`) |
| `AZURE_AI_FOUNDRY_API_KEY` | No | API key — omit to use `DefaultAzureCredential` (`az login`) |

## Key Notes

- No unit tests yet — add them under a `tests/` directory when writing new logic
- HTML intermediate is intentional: plain text loses 2D layout; HTML `rowspan`/`colspan` faithfully encodes merged-cell geometry for the model
