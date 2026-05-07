"""
sheet_classifier.py
Classifies each Excel sheet tab into one of three conversion pipelines.
"""

from __future__ import annotations

AI_FULL: frozenset[str] = frozenset({
    "Cover Sheet",
    "Index",
    "General Info",
    "Ordering Guides",
})

LOCAL_TABLE: frozenset[str] = frozenset({
    "DataSet",
    "Changes",
})


def classify(sheet_name: str) -> str:
    """
    Return the pipeline to use for the given sheet name.

    Returns:
        "ai_full"       -- send full HTML to AI model
        "local_table"   -- convert locally without AI
        "ai_non_table"  -- strip grid rows, send text-only HTML to AI
    """
    if sheet_name in AI_FULL:
        return "ai_full"
    if sheet_name in LOCAL_TABLE:
        return "local_table"
    return "ai_non_table"
