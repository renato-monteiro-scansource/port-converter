"""
pdf_downloader.py
Extracts PDF URLs from a Markdown file and downloads them in parallel.
Used after converting the 'Ordering Guides' sheet to collect all linked PDFs.
"""

from __future__ import annotations

import concurrent.futures
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path

def _build_ssl_context() -> ssl.SSLContext:
    """
    Build an SSL context using the platform's native trust store.
    On macOS this uses SecureTransport (via truststore) which handles
    SSL-inspecting corporate proxies without certificate errors.
    Falls back through Keychain export → certifi → default.
    Applies OP_IGNORE_UNEXPECTED_EOF (Python 3.11+) to handle TLS 1.3
    connections dropped by corporate SSL-inspection proxies.
    """
    _ignore_eof = getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0)

    def _harden(ctx: ssl.SSLContext) -> ssl.SSLContext:
        if _ignore_eof:
            ctx.options |= _ignore_eof
        return ctx

    # 1. truststore — native macOS SecureTransport (best for corporate proxies)
    try:
        import truststore
        ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        return _harden(ctx)
    except Exception:
        pass

    # 2. macOS Keychain — two separate commands (security doesn't accept multiple paths)
    import subprocess, tempfile, os
    keychains = [
        "/Library/Keychains/System.keychain",
        "/System/Library/Keychains/SystemRootCertificates.keychain",
    ]
    pem_data = b""
    for kc in keychains:
        try:
            result = subprocess.run(
                ["security", "find-certificate", "-a", "-p", kc],
                capture_output=True, timeout=10,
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

    # 3. certifi bundle
    try:
        import certifi
        return _harden(ssl.create_default_context(cafile=certifi.where()))
    except ImportError:
        pass

    return _harden(ssl.create_default_context())


_SSL_CONTEXT = _build_ssl_context()

# Matches [link text](https://...url) — captures the URL part
_MD_LINK_RE = re.compile(r"\[([^\]]*?)\]\((https?://[^)]+)\)", re.IGNORECASE)
# Matches bare https://... URLs not already inside () or []
_BARE_URL_RE = re.compile(r"(?<![(\[])https?://\S+", re.IGNORECASE)

_STRIP_TRAILING = ").,;'\""


def extract_pdf_urls(md_text: str) -> list[str]:
    """Return deduplicated list of PDF URLs found in a Markdown string."""
    seen: set[str] = set()
    urls: list[str] = []

    for _, url in _MD_LINK_RE.findall(md_text):
        url = url.rstrip(_STRIP_TRAILING)
        if url.lower().endswith(".pdf") and url not in seen:
            seen.add(url)
            urls.append(url)

    for url in _BARE_URL_RE.findall(md_text):
        url = url.rstrip(_STRIP_TRAILING)
        if url.lower().endswith(".pdf") and url not in seen:
            seen.add(url)
            urls.append(url)

    return urls


def _safe_filename(url: str) -> str:
    """Derive a safe local filename from a URL."""
    name = url.split("/")[-1].split("?")[0]
    name = re.sub(r"[^\w.\-]", "_", name)
    return name or "file.pdf"


def _download_one(url: str, dest_dir: Path) -> tuple[str, Path | None, str]:
    """Download a single PDF. Returns (url, dest_path_or_None, status_message)."""
    filename = _safe_filename(url)
    dest = dest_dir / filename
    if dest.exists():
        return url, dest, "skipped (already exists)"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "port-converter/1.0"})
        with urllib.request.urlopen(req, timeout=30, context=_SSL_CONTEXT) as resp:
            dest.write_bytes(resp.read())
        return url, dest, "ok"
    except Exception as exc:
        return url, None, str(exc)


def download_pdfs(
    md_path: Path,
    output_dir: Path,
    max_workers: int = 8,
) -> list[tuple[str, Path | None, str]]:
    """
    Parse a Markdown file for PDF links and download them all in parallel.

    Args:
        md_path:     Path to the .md file (e.g. output/Ordering_Guides.md).
        output_dir:  Root output directory; PDFs are saved to output_dir/pdfs/.
        max_workers: Number of parallel download threads (default 8).

    Returns:
        List of (url, dest_path | None, status) tuples — one per PDF URL found.
    """
    md_text = md_path.read_text(encoding="utf-8")
    urls = extract_pdf_urls(md_text)
    if not urls:
        return []

    pdf_dir = output_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)

    results: list[tuple[str, Path | None, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_download_one, url, pdf_dir): url for url in urls}
        for future in concurrent.futures.as_completed(futures, timeout=300):
            try:
                results.append(future.result())
            except Exception as exc:
                url = futures[future]
                results.append((url, None, str(exc)))
    return results

