"""
converter.py
Calls an Azure AI Foundry model to convert an HTML sheet representation into
GitHub-flavoured Markdown and writes the result to disk.
"""

from __future__ import annotations

import concurrent.futures
import csv
import io
import os
import threading
import time as _time
from pathlib import Path

from azure.ai.inference import ChatCompletionsClient
from azure.ai.inference.models import SystemMessage, UserMessage
from azure.core.credentials import AzureKeyCredential
from azure.identity import DefaultAzureCredential

from spinner import Spinner

_SYSTEM_PROMPT_FIRST = (
    "You are a document converter. "
    "You receive an HTML table that represents part of an Excel pricing spreadsheet sheet. "
    "Convert it to clean GitHub-flavored Markdown following these rules:\n"
    "- Table rows that span the full column width (single large cell, or <p> inside a wide colspan) become ## headings.\n"
    "- Data grids (multiple columns, regular rows) become Markdown tables with a header row and --- separator.\n"
    "- Empty cells inside tables can be left blank (just keep the | separator).\n"
    "- Inline text that is not part of a data grid stays as plain paragraph text.\n"
    "- Bold content (<strong>) in headings stays bold (**text**); in table cells, render as plain text.\n"
    "- Do NOT include any HTML or explanation — output only the final Markdown.\n"
    "- Start with a # heading containing the sheet name provided by the user."
)

_SYSTEM_PROMPT_CONTINUE = (
    "You are a document converter continuing a previous conversion. "
    "You receive another HTML table chunk from the same Excel sheet. "
    "Apply the same rules as before: wide single-cell rows become ## headings, "
    "data grids become Markdown tables, text stays as paragraphs. "
    "Do NOT repeat the # title. Do NOT include HTML or explanation -- output only Markdown."
)

_SYSTEM_PROMPT_TEXT_ONLY = (
    "You are a document converter. "
    "You receive an HTML table extracted from an Excel pricing spreadsheet tab. "
    "The table contains ONLY headings, product-group titles, and short text descriptions -- "
    "large pricing grids have already been removed. "
    "Convert it to clean GitHub-flavored Markdown following these rules:\n"
    "- Rows with a single cell (or a wide colspan <p> element) become ## headings.\n"
    "- Small 2-column note/legend tables (e.g. RMA details, bundle descriptions) "
    "become Markdown tables.\n"
    "- Short descriptive text outside tables stays as plain paragraph text.\n"
    "- Bold content (<strong>) in headings stays bold (**text**); in table cells, "
    "render as plain text.\n"
    "- Do NOT include any HTML or explanation -- output only the final Markdown.\n"
    "- Start with a # heading containing the sheet name provided by the user."
)

_SYSTEM_PROMPT_TEXT_ONLY_CONTINUE = (
    "You are a document converter continuing a previous conversion. "
    "You receive another HTML chunk from the same sheet (headings and text only, no pricing grids). "
    "Apply the same rules: single-cell rows become ## headings, small note tables become "
    "Markdown tables, text stays as paragraphs. "
    "Do NOT repeat the # title. Do NOT include HTML or explanation -- output only Markdown."
)


def _make_client() -> ChatCompletionsClient:
    endpoint = os.environ["AZURE_AI_FOUNDRY_ENDPOINT"]
    api_key = os.environ.get("AZURE_AI_FOUNDRY_API_KEY")
    if api_key:
        credential = AzureKeyCredential(api_key)
    else:
        credential = DefaultAzureCredential()
    return ChatCompletionsClient(endpoint=endpoint, credential=credential)


def convert_sheet(
    client: ChatCompletionsClient,
    sheet_name: str,
    html_chunks: list[str],
    output_dir: Path,
    mode: str = "ai_full",
) -> Path:
    """
    Convert a single sheet's HTML chunks to Markdown via the Foundry model and
    write the combined result to output_dir/<sheet_name>.md.

    Args:
        client:      Foundry ChatCompletionsClient.
        sheet_name:  Used in the heading and continuation prompt.
        html_chunks: List of HTML strings from workbook_to_html.
        output_dir:  Directory to write the .md file.
        mode:        "ai_full" or "ai_non_table" -- selects the system prompt.
    """
    model = os.environ["AZURE_AI_FOUNDRY_MODEL"]
    n = len(html_chunks)
    parts: list[str | None] = [None] * n

    # Select system prompts based on mode
    if mode == "ai_non_table":
        first_prompt = _SYSTEM_PROMPT_TEXT_ONLY
        cont_prompt = _SYSTEM_PROMPT_TEXT_ONLY_CONTINUE
    else:
        first_prompt = _SYSTEM_PROMPT_FIRST
        cont_prompt = _SYSTEM_PROMPT_CONTINUE

    def _call_chunk(idx: int, html: str) -> tuple[int, str, object, float]:
        is_first = idx == 0
        system_prompt = first_prompt if is_first else cont_prompt
        chunk_label = f"{idx + 1}/{n}"
        user_content = (
            f"Sheet name: {sheet_name}\n\nHTML (chunk {chunk_label}):\n{html}"
            if is_first
            else f"HTML (chunk {chunk_label}):\n{html}"
        )
        t = _time.monotonic()
        content_parts: list[str] = []
        usage = None

        response = client.complete(
            model=model,
            messages=[
                SystemMessage(content=system_prompt),
                UserMessage(content=user_content),
            ],
            stream=True,
        )
        for update in response:
            if update.choices and update.choices[0].delta and update.choices[0].delta.content:
                content_parts.append(update.choices[0].delta.content)
            if hasattr(update, "usage") and update.usage:
                usage = update.usage

        return idx, "".join(content_parts), usage, _time.monotonic() - t

    if n == 1:
        html = html_chunks[0]
        print(f"       Calling model: 1 chunk ({len(html):,} chars) …", flush=True)
        with Spinner("waiting for model"):
            idx, content, usage, elapsed = _call_chunk(0, html)
        tokens_info = (
            f"{usage.prompt_tokens:,} in / {usage.completion_tokens:,} out" if usage else "usage N/A"
        )
        print(f"       Done ({elapsed:.1f}s, {tokens_info})")
        parts[0] = content
    else:
        max_workers = min(n, 4)
        total_chars = sum(len(h) for h in html_chunks)
        print(
            f"       Calling model: {n} chunks ({total_chars:,} chars total, {max_workers} parallel) …",
            flush=True,
        )
        done_count = 0
        t_start = _time.monotonic()
        with Spinner(f"0/{n} chunks done") as sp:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(_call_chunk, idx, html): idx
                    for idx, html in enumerate(html_chunks)
                }
                for future in concurrent.futures.as_completed(futures):
                    idx, content, usage, elapsed = future.result()
                    parts[idx] = content
                    done_count += 1
                    tokens_info = (
                        f"{usage.prompt_tokens:,}in/{usage.completion_tokens:,}out"
                        if usage else ""
                    )
                    sp.update(
                        f"{done_count}/{n} chunks done — "
                        f"chunk {idx + 1} took {elapsed:.0f}s  {tokens_info}"
                    )
        print(f"       Done ({_time.monotonic() - t_start:.1f}s total, {n} chunks)")

    markdown = "\n\n".join(p for p in parts if p is not None)

    # Sanitize sheet name for use as a filename
    safe_name = "".join(c if c.isalnum() or c in " -_" else "_" for c in sheet_name).strip()
    out_path = output_dir / f"{safe_name}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")
    return out_path


def convert_sheet_local(
    sheet_name: str,
    records: list[dict],
    output_dir: Path,
) -> Path:
    """
    Write pre-computed records for a LOCAL_TABLE sheet (DataSet, Changes) to a
    CSV file.  Records are produced by excel_to_json.sheet_to_records() —
    no HTML intermediate, no AI call.

    Output is written to output_dir/<sheet_name>.csv.
    Returns the output path.
    """
    safe_name = "".join(c if c.isalnum() or c in " -_" else "_" for c in sheet_name).strip()
    out_path = output_dir / f"{safe_name}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if records:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(records[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
        out_path.write_text(buf.getvalue(), encoding="utf-8")
    else:
        out_path.write_text("", encoding="utf-8")

    print(f"       Done — {len(records):,} records → {out_path.name}", flush=True)
    return out_path
