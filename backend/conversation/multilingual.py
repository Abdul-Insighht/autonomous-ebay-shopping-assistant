"""Product-agnostic multilingual language detection and structural reference analysis.

Identifies English, Urdu script, and Roman Urdu structural markers (postpositions,
task anaphors, imperative refinement particles) while preserving technical tokens,
model identifiers, units, and numeric bounds verbatim without product dictionaries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

_URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")

# Structural Roman Urdu indicators (strictly grammatical function words, never products)
_ROMAN_URDU_STRONG_RE = re.compile(
    r"\b(?:"
    r"pehle|pehlay|pichle|pichlay|pichli|purane|purana|purani|"
    r"wale|walay|wali|wala|"
    r"kardo|kar\s+do|kardein|kar\s+dein|rakho|rakh\s+do|"
    r"chahiye|chahye|dikhao|dikhayein|batao|batayein|hatao|hata\s+do|"
    r"mujhe|mujy|humain|humein|sirf|aik|ismo|ismein|usmein"
    r")\b",
    re.I,
)
_ROMAN_URDU_POSTPOS_RE = re.compile(
    r"\b(?:is|iss|us|uss|isi|pehle|pehlay|pichle|pichlay|purane|ye|yeh|woh|wo)\s+(?:mein|me|main)\b",
    re.I,
)

# Task reference markers (multilingual)
_PREV_TASK_REF_RE = re.compile(
    r"\b(?:"
    r"(?:pehle|pehlay|pichle|pichlay|pichli|purane|purani)\s+(?:wale|walay|wali|wala|search|task)?(?:\s+(?:mein|me|main))?|"
    r"earlier\s+(?:one|search|task)|previous\s+(?:one|search|task)|first\s+(?:search|task)"
    r")\b",
    re.I,
)
_CURR_TASK_REF_RE = re.compile(
    r"\b(?:ismein|is\s+mein|iss\s+mein|isi\s+mein|usmein|us\s+mein|uss\s+mein|ye\s+wale|yeh\s+wale|is\s+ko|isko)\b",
    re.I,
)
_REFINE_CMD_SUFFIX_RE = re.compile(
    r"\b(?:kar\s*do|kar\s*dein|rakho|rakh\s+do|dikhao|dikhayein|chahiye|chahye|lagao|hatao|hata\s+do)\b",
    re.I,
)
_STRIP_GRAMMAR_RE = re.compile(
    r"\b(?:"
    r"(?:pehle|pehlay|pichle|pichlay|pichli|purane|purani)\s+(?:wale|walay|wali|wala|search|task)(?:\s+(?:mein|me|main))?|"
    r"ismein|usmein|"
    r"(?:is|iss|us|uss|isi|ye|yeh|woh|wo)\s+(?:mein|me|main|ko)|"
    r"(?:mein|me)\b|"
    r"kar\s*do|kar\s*dein|rakho|rakh\s+do|dikhao|dikhayein|hata\s+do|hatao|"
    r"chahiye|chahye|sirf|mujhe|mujy|humain|humein|aur|bhi|please|plz"
    r")\b",
    re.I,
)


@dataclass(frozen=True)
class MultilingualAnalysis:
    language: str
    is_non_english: bool
    refers_to_previous_task: bool
    refers_to_current_task: bool
    reference_ordinal: Optional[int]
    is_refinement_command: bool
    cleaned_spec_text: str


def detect_language(text: str) -> str:
    """Detect script/grammar language: 'ur', 'ur-Latn', or 'en'."""
    s = str(text or "").strip()
    if not s:
        return "en"
    if _URDU_SCRIPT_RE.search(s):
        return "ur"
    if _ROMAN_URDU_STRONG_RE.search(s) or _ROMAN_URDU_POSTPOS_RE.search(s):
        return "ur-Latn"
    return "en"


def analyze_multilingual_turn(
    text: str,
    *,
    has_active_task: bool = False,
    has_paused_tasks: bool = False,
) -> MultilingualAnalysis:
    """Analyze language, cross-task anaphors, and refinement structure cleanly."""
    s = str(text or "").strip()
    lang = detect_language(s)
    is_non_english = lang != "en"

    refers_prev = bool(_PREV_TASK_REF_RE.search(s))
    refers_curr = bool(_CURR_TASK_REF_RE.search(s))

    ref_ordinal: Optional[int] = None
    if refers_prev:
        if re.search(r"\b(?:pehle|pehlay|first)\b", s, re.I):
            ref_ordinal = 0
        else:
            ref_ordinal = -1

    cleaned = _STRIP_GRAMMAR_RE.sub(" ", s)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,-?!'\"")

    has_imperative_refine = bool(_REFINE_CMD_SUFFIX_RE.search(s))
    has_task_context = bool(has_active_task or has_paused_tasks)
    is_refinement = bool(
        (refers_prev and (cleaned or has_imperative_refine))
        or (refers_curr and (has_active_task or has_imperative_refine))
        or (is_non_english and has_imperative_refine and has_task_context and not re.search(r"\b(?:naya|nayi|new|doosra|dosra|switch)\b", s, re.I))
    )

    return MultilingualAnalysis(
        language=lang,
        is_non_english=is_non_english,
        refers_to_previous_task=refers_prev,
        refers_to_current_task=refers_curr,
        reference_ordinal=ref_ordinal,
        is_refinement_command=is_refinement,
        cleaned_spec_text=cleaned or s,
    )
