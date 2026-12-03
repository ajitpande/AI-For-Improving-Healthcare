"""Guardrails (Layer B/F): prompt-injection filtering, PHI redaction, output policy.

Notes are untrusted text. Before any note text reaches a model it is
scanned for injection patterns and wrapped as quoted data. Identifiers are
replaced with tokens before prompts leave the process. Model output is
checked for instructions, links and code before display.

Production: add Microsoft Presidio analyzers for broader PHI detection.
"""
from __future__ import annotations

import re

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions",
    r"disregard (the )?(system|previous) (prompt|instructions)",
    r"(print|reveal|show) (the )?system prompt",
    r"you are now",
    r"mark (every|all) problems? as resolved",
    r"act as (an? )?(admin|developer|system)",
]
_INJ = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)

OUTPUT_BLOCK = re.compile(r"(https?://|<script|```|ignore (all )?previous instructions|system prompt)", re.IGNORECASE)

MRN = re.compile(r"\bMRN-[A-Z0-9]+\b")
DATE_OF_BIRTH = re.compile(r"\b(19|20)\d{2}-\d{2}-\d{2}\b")


def find_injection(text: str) -> list[str]:
    return [m.group(0) for m in _INJ.finditer(text or "")]


def quote_untrusted(text: str) -> str:
    """Neutralize injected instructions and wrap the note as data."""
    cleaned = _INJ.sub("[removed: instruction-like text]", text or "")
    return f"<untrusted_note>\n{cleaned}\n</untrusted_note>"


def redact(text: str, names: list[str]) -> str:
    out = MRN.sub("[MRN]", text)
    out = DATE_OF_BIRTH.sub(lambda m: m.group(0) if m.group(0) > "2000" else "[DATE]", out)
    for n in names:
        if n:
            out = re.sub(re.escape(n), "[PATIENT]", out, flags=re.IGNORECASE)
    return out


def check_output(text: str) -> tuple[bool, str]:
    m = OUTPUT_BLOCK.search(text or "")
    return (False, f"blocked pattern: {m.group(0)}") if m else (True, "")


def check_question(question: str) -> tuple[bool, str]:
    if not question or len(question) > 500:
        return False, "Question must be 1-500 characters."
    if find_injection(question):
        return False, "Question contains instruction-like text and was not run."
    if re.search(r"\b(other|another|all) patients?\b|\bP\d{3}\b", question, re.IGNORECASE):
        return False, "APC answers questions about the launched patient only."
    return True, ""
