"""
download_manuals.py
Standalone entry point for the Fortinet hardware manual downloader.

Downloads all Fortinet hardware PDF manuals from docs.fortinet.com and saves
them to output/pdfs/fortinet-manuals/.

Setup (one-time):
    pip install -r agent/requirements.txt
    playwright install chromium

Usage:
    python agent/download_manuals.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running from repo root or from agent/
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fortinet_manual_downloader import download_all_manuals  # noqa: E402

OUTPUT_DIR = ROOT / "output"


def main() -> None:
    print("Fortinet Hardware Manual Downloader")
    print(f"  Output : {OUTPUT_DIR / 'pdfs' / 'fortinet-manuals'}")
    print()
    download_all_manuals(OUTPUT_DIR)


if __name__ == "__main__":
    main()
