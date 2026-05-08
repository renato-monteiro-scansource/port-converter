"""
fortinet_manual_downloader.py
Downloads all Fortinet hardware PDF manuals from docs.fortinet.com.

Pipeline:
  Phase 1 — Load guide URLs from the local sitemap (output/hardware_sitemap.xml),
             filtered to only the products listed in the hardware-guides menu.
             If the sitemap file is absent, it is downloaded automatically.
  Phase 2 — Fetch each guide page HTML with urllib (parallel, same SSL context
             used throughout the project — works through corporate proxies).
             Regex-extract the fortinetweb.s3 PDF link from the raw HTML.
  Phase 3 — Download PDFs in parallel with urllib  →  output/pdfs/fortinet-manuals/

No browser or Playwright required.

Usage (standalone — see download_manuals.py):
    python agent/download_manuals.py

Usage (via main.py flag):
    python agent/main.py --download-manuals
"""

from __future__ import annotations

import concurrent.futures
import gzip
import re
import ssl
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DOCS_BASE = "https://docs.fortinet.com"
SITEMAP_URL = "https://docs.fortinet.com/document_hardware_1.xml.gz"
OUTPUT_SUBDIR = "fortinet-manuals"
SITEMAP_CACHE_NAME = "hardware_sitemap.xml"

# Product slugs that appear in the hardware-guides menu
# (extracted from ul.hardware-guides-menu-category-items on docs.fortinet.com)
MENU_PRODUCT_SLUGS: frozenset[str] = frozenset([
    "fortiaiops",
    "fortianalyzer",
    "fortianalyzer-bigdata",
    "fortiadc",
    "fortiap",
    "fortiap-u",
    "fortiauthenticator",
    "fortibranchsase",
    "forticache",
    "forticamera",
    "forticarrier",
    "forticontroller",
    "fortiddos",
    "fortiddos-f",
    "fortideceptor",
    "fortiextender",
    "fortifone",
    "fortigate",
    "fortigate-5000",
    "fortigate-6000",
    "fortigate-7000",
    "fortihypervisor",
    "fortiisolator",
    "fortimail",
    "fortimanager",
    "fortinac",
    "fortindr",
    "fortindr-cloud",
    "fortiproxy",
    "fortirecorder",
    "fortirps",
    "fortisandbox",
    "fortisiem",
    "fortiswitch",
    "fortitester",
    "fortitoken",
    "fortivoice-enterprise",
    "fortiwan",
    "fortiweb",
    "wireless-controller",  # FortiWLC
    "fortiwlm",
])

# Matches PDF links hosted on Fortinet's S3 bucket (present in raw page HTML)
_PDF_URL_RE = re.compile(
    r"https://fortinetweb\.s3\.amazonaws\.com/[^\s\"'<>]+\.pdf",
    re.IGNORECASE,
)

# URL segment pattern: /document/<product>/hardware/
_GUIDE_URL_RE = re.compile(r"/document/([^/]+)/hardware/")

_SAFE_RE = re.compile(r"[^\w.\-]")

# Max parallel workers
_DEFAULT_SCRAPE_WORKERS = 12
_DEFAULT_DOWNLOAD_WORKERS = 8
_REQUEST_TIMEOUT = 30

# ---------------------------------------------------------------------------
# SSL context — handles corporate SSL-inspecting proxies
# ---------------------------------------------------------------------------

_IGNORE_EOF = getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0)  # Python 3.11+


def _harden(ctx: ssl.SSLContext) -> ssl.SSLContext:
    if _IGNORE_EOF:
        ctx.options |= _IGNORE_EOF
    return ctx


def _build_ssl_context() -> ssl.SSLContext:
    try:
        import truststore
        return _harden(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass

    import subprocess
    import tempfile
    import os

    keychains = [
        "/Library/Keychains/System.keychain",
        "/System/Library/Keychains/SystemRootCertificates.keychain",
    ]
    pem_data = b""
    for kc in keychains:
        try:
            result = subprocess.run(
                ["security", "find-certificate", "-a", "-p", kc],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                pem_data += result.stdout
        except Exception:
            pass

    if pem_data:
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pem") as f:
                f.write(pem_data)
                tmp = f.name
            ctx = ssl.create_default_context(cafile=tmp)
            os.unlink(tmp)
            return _harden(ctx)
        except Exception:
            pass

    try:
        import certifi
        return _harden(ssl.create_default_context(cafile=certifi.where()))
    except ImportError:
        pass

    return _harden(ssl.create_default_context())


_SSL_CONTEXT = _build_ssl_context()


# ---------------------------------------------------------------------------
# Phase 1 — Load guide URLs from sitemap, filtered to menu products
# ---------------------------------------------------------------------------

def _download_sitemap() -> bytes:
    """Download and decompress the hardware sitemap. Returns raw XML bytes."""
    req = urllib.request.Request(
        SITEMAP_URL,
        headers={"User-Agent": "port-converter/1.0", "Accept-Encoding": "identity"},
    )
    with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT, context=_SSL_CONTEXT) as resp:
        raw = resp.read()
    try:
        return gzip.decompress(raw)
    except OSError:
        return raw


def load_guide_urls(output_dir: Path) -> list[str]:
    """
    Return filtered guide-page URLs for all products in the hardware-guides menu.

    Loads from output_dir/hardware_sitemap.xml if present;
    downloads and caches it otherwise.
    """
    sitemap_path = output_dir / SITEMAP_CACHE_NAME
    if sitemap_path.exists():
        xml_bytes = sitemap_path.read_bytes()
    else:
        xml_bytes = _download_sitemap()
        sitemap_path.write_bytes(xml_bytes)

    root = ET.fromstring(xml_bytes.decode("utf-8"))
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

    urls: list[str] = []
    for loc in root.findall(".//sm:loc", ns):
        url = (loc.text or "").strip()
        m = _GUIDE_URL_RE.search(url)
        if m and m.group(1) in MENU_PRODUCT_SLUGS:
            urls.append(url)

    return list(dict.fromkeys(urls))  # deduplicate, preserve order


# ---------------------------------------------------------------------------
# Phase 2 — Fetch each guide page HTML and extract the PDF URL
# ---------------------------------------------------------------------------

def _fetch_pdf_url(guide_url: str) -> tuple[str, str | None]:
    """
    Fetch a hardware guide page with urllib and regex-extract the PDF link.
    Returns (guide_url, pdf_url | None).
    """
    try:
        req = urllib.request.Request(
            guide_url,
            headers={"User-Agent": "port-converter/1.0"},
        )
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT, context=_SSL_CONTEXT) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        m = _PDF_URL_RE.search(html)
        return guide_url, m.group(0) if m else None
    except Exception as exc:
        return guide_url, None


def scrape_pdf_links(
    guide_urls: list[str],
    max_workers: int = _DEFAULT_SCRAPE_WORKERS,
) -> dict[str, str | None]:
    """
    Fetch all guide pages in parallel and return {guide_url: pdf_url | None}.
    """
    results: dict[str, str | None] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_fetch_pdf_url, url): url for url in guide_urls}
        for future in concurrent.futures.as_completed(futures, timeout=600):
            try:
                guide_url, pdf_url = future.result()
                results[guide_url] = pdf_url
            except Exception as exc:
                url = futures[future]
                results[url] = None
    return results


# ---------------------------------------------------------------------------
# Phase 3 — Download PDFs
# ---------------------------------------------------------------------------

def _safe_filename(url: str) -> str:
    name = url.split("/")[-1].split("?")[0]
    name = _SAFE_RE.sub("_", name)
    return name or "file.pdf"


def _download_one(url: str, dest_dir: Path) -> tuple[str, Path | None, str]:
    filename = _safe_filename(url)
    dest = dest_dir / filename
    if dest.exists():
        return url, dest, "skipped (already exists)"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "port-converter/1.0"})
        with urllib.request.urlopen(req, timeout=60, context=_SSL_CONTEXT) as resp:
            dest.write_bytes(resp.read())
        return url, dest, "ok"
    except Exception as exc:
        return url, None, str(exc)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def download_all_manuals(
    output_dir: Path,
    scrape_workers: int = _DEFAULT_SCRAPE_WORKERS,
    download_workers: int = _DEFAULT_DOWNLOAD_WORKERS,
) -> None:
    """
    Full pipeline: sitemap → guide pages → PDF URLs → download.

    Args:
        output_dir:       Root output directory. Sitemap cached here; PDFs go to
                          output_dir/pdfs/fortinet-manuals/.
        scrape_workers:   Parallel urllib threads for fetching guide pages.
        download_workers: Parallel urllib threads for downloading PDFs.
    """
    from spinner import Spinner  # local import (agent/ must be on sys.path)

    pdf_dir = output_dir / "pdfs" / OUTPUT_SUBDIR
    pdf_dir.mkdir(parents=True, exist_ok=True)

    # ── Phase 1: load guide URLs from sitemap ─────────────────────────────
    sitemap_path = output_dir / SITEMAP_CACHE_NAME
    if sitemap_path.exists():
        print(f"  Loading sitemap from cache: {sitemap_path.name}")
    else:
        print(f"  Downloading hardware sitemap …")

    with Spinner("Loading hardware guide URLs from sitemap"):
        try:
            guide_urls = load_guide_urls(output_dir)
        except Exception as exc:
            print(f"\n  ERROR loading sitemap: {exc}", file=sys.stderr)
            sys.exit(1)

    print(f"  {len(guide_urls):,} hardware guide page(s) matched ({len(MENU_PRODUCT_SLUGS)} products)")

    # ── Phase 2: scrape PDF links from each guide page ────────────────────
    print(f"  Fetching PDF links from guide pages ({scrape_workers} parallel requests) …")
    with Spinner(f"Scraping {len(guide_urls):,} guide pages"):
        pdf_map = scrape_pdf_links(guide_urls, max_workers=scrape_workers)

    pdf_urls = [u for u in pdf_map.values() if u]
    missing = len(pdf_map) - len(pdf_urls)
    print(
        f"  PDF links found: {len(pdf_urls):,}  |  pages without PDF: {missing:,}"
    )

    if not pdf_urls:
        print("  Nothing to download.")
        return

    # ── Phase 3: download PDFs ────────────────────────────────────────────
    # Deduplicate — multiple guide pages can link to the same PDF file
    unique_pdf_urls = list(dict.fromkeys(pdf_urls))
    dupes = len(pdf_urls) - len(unique_pdf_urls)
    if dupes:
        print(f"  ({dupes} duplicate PDF URLs removed)")

    print(f"  Downloading {len(unique_pdf_urls):,} PDF(s) to {pdf_dir} …")
    with Spinner(f"Downloading {len(unique_pdf_urls)} PDF(s)"):
        results: list[tuple[str, Path | None, str]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=download_workers) as executor:
            futures = {
                executor.submit(_download_one, url, pdf_dir): url
                for url in unique_pdf_urls
            }
            for future in concurrent.futures.as_completed(futures, timeout=600):
                try:
                    results.append(future.result())
                except Exception as exc:
                    url = futures[future]
                    results.append((url, None, str(exc)))

    ok = sum(1 for _, _, s in results if s == "ok")
    skipped = sum(1 for _, _, s in results if "skipped" in s)
    failed = len(results) - ok - skipped

    print(f"  Done — {ok} downloaded, {skipped} cached, {failed} failed")
    if failed:
        for url, _, status in results:
            if "skipped" not in status and status != "ok":
                print(f"    ✗  {url}  [{status}]")

