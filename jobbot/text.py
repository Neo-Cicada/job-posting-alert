"""Clean-up helpers for the extra details shown in a job message."""

from __future__ import annotations

import html
import re

SUMMARY_LIMIT = 200
MAX_TAGS = 5

_TAG = re.compile(r"<[^>]+>")
_BLOCK_END = re.compile(r"</(p|div|li|h[1-6]|ul|ol|tr)>|<br\s*/?>", re.I)

_JOB_TYPES = {
    "fulltime": "Full-time",
    "parttime": "Part-time",
    "contractor": "Contract",
    "contract": "Contract",
    "freelance": "Freelance",
    "temporary": "Temporary",
    "intern": "Internship",
    "internship": "Internship",
}


def _repair(text: str) -> str:
    """Some boards send UTF-8 text read as Latin-1 ("DoiTâ\x80\x99s" for
    "DoiT’s"). Reverse that when the whole text converts cleanly; otherwise
    leave it alone."""
    for encoding in ("latin-1", "cp1252"):
        try:
            return text.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


def plain(raw) -> str:
    """Text without HTML tags, entities or line breaks."""
    text = _BLOCK_END.sub(" ", _repair(str(raw or "")))
    text = html.unescape(_TAG.sub("", text))
    text = text.replace("*", "")  # Markdown bold markers left in some descriptions
    return " ".join(text.split())


def summarize(raw, limit: int = SUMMARY_LIMIT) -> str | None:
    """The start of a description, cut at a word and ended with "…"."""
    text = plain(raw)
    if not text:
        return None
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit]
    return cut.rstrip(" ,;:-–—(") + "…"


def _as_list(values) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    return [plain(v) for v in values if plain(v)]


def job_type_label(values) -> str | None:
    """"FULLTIME", "Full Time", ["Full-Time"], "Contractor" -> "Full-time", "Contract".
    Several types are joined with "/". Unknown values are shown as given."""
    labels: list[str] = []
    for value in _as_list(values):
        label = _JOB_TYPES.get(re.sub(r"[^a-z]", "", value.lower()), value)
        if label not in labels:
            labels.append(label)
    return "/".join(labels) or None


def top_tags(values, limit: int = MAX_TAGS, skip: tuple[str, ...] = ()) -> list[str]:
    """Up to `limit` tags from a list or a comma-separated string, without
    blanks, repeats or anything in `skip` (compared without case)."""
    if isinstance(values, str):
        values = re.split(r",\s*(?:and\s+)?", values)
    seen = {s.casefold() for s in skip}
    tags: list[str] = []
    for tag in _as_list(values):
        if tag.casefold() not in seen:
            seen.add(tag.casefold())
            tags.append(tag)
    return tags[:limit]
