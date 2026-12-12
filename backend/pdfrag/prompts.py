"""Built-in prompt library and template variables.

Variables a template may use:
  {selection}  text selected in the PDF or the text panel
  {title}      paper title
  {page}       current page number
  {page_text}  the extracted text of the current page
  {language}   the answer language chosen in the chat panel
"""
from __future__ import annotations

import re
from typing import Any

BUILTIN_PROMPTS: list[dict[str, str]] = [
    {"name": "TL;DR card", "category": "summary", "template":
        "Give a reading card for this paper in {language}: one-sentence TL;DR, research question, method, data, main results (with numbers), limitations, and what is new compared with prior work."},
    {"name": "Summary: 3 levels", "category": "summary", "template":
        "Summarise this paper in {language} at three levels: (1) one sentence, (2) one paragraph, (3) a detailed section-by-section summary."},
    {"name": "Summarise this section", "category": "summary", "template":
        "Summarise the section of the paper that contains page {page} in {language}, keeping every key number and definition."},
    {"name": "Translate selection", "category": "translate", "template":
        "Translate this passage into fluent academic {language}. Keep formulas, citations and technical terms (add the English term in parentheses the first time):\n\n{selection}"},
    {"name": "Translate page", "category": "translate", "template":
        "Translate page {page} into fluent academic {language}, paragraph by paragraph, keeping formulas and tables:\n\n{page_text}"},
    {"name": "Explain simply", "category": "explain", "template":
        "Explain this passage in simple {language} as if to a smart student new to the field. Define each technical term:\n\n{selection}"},
    {"name": "Explain formula", "category": "explain", "template":
        "Explain this formula step by step in {language}: what each symbol means, what the formula computes, and why it is used here:\n\n{selection}"},
    {"name": "Method and data", "category": "extract", "template":
        "List the methods, models, datasets, metrics and hyper-parameters used in this paper as a table, in {language}."},
    {"name": "Critique", "category": "review", "template":
        "Act as a demanding peer reviewer. In {language}, list the paper's strengths, weaknesses, threats to validity, missing baselines and unsupported claims, each tied to the passage it concerns."},
    {"name": "Research questions", "category": "review", "template":
        "Based on this paper's limitations and results, propose five follow-up research questions in {language}, each with a one-line method idea."},
    {"name": "Key references", "category": "extract", "template":
        "Which cited works does this paper build on most? List them with what the paper takes from each, in {language}."},
    {"name": "Glossary", "category": "extract", "template":
        "Build a glossary of the paper's technical terms: English term, {language} equivalent, one-line definition."},
]

VAR_RE = re.compile(r"\{(selection|title|page|page_text|language)\}")


def fill(template: str, values: dict[str, Any]) -> str:
    return VAR_RE.sub(lambda m: str(values.get(m.group(1), "") or ""), template)
