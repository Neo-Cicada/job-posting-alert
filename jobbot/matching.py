"""The three matching rules: posted in the last 24 hours, title, region."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .models import Job

MAX_AGE = timedelta(hours=24)
FUTURE_TOLERANCE = timedelta(minutes=10)  # allow for small clock differences

# A location inside the Philippines.
_PH_LOCATION = re.compile(
    r"\b(philippines|pilipinas|manila|cebu|davao|quezon city|makati|taguig|pasig)\b", re.I
)
# A remote region that includes the Philippines. "Anywhere" only counts when it
# is not narrowed down afterwards ("Anywhere in the US" must not match).
_OPEN_REGION = re.compile(
    r"\b(philippines|asia|apac|asia[- ]pacific|worldwide|world[- ]wide|global)\b"
    r"|\banywhere\b(?!\s+in\s+(?!the\s+world\b))",
    re.I,
)
# Location text that says nothing about the allowed region.
_UNSTATED = re.compile(r"^(remote|fully remote|remote only|100% remote|n/?a|-)?$", re.I)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def is_recent(posted_at: datetime, now: datetime) -> bool:
    """True if posted within the last 24 hours."""
    return now - MAX_AGE <= posted_at <= now + FUTURE_TOLERANCE


def title_matches(title: str, job_titles: list[str], exclude: list[str]) -> bool:
    """Title contains one of job_titles (substring, case-insensitive) and none of
    the exclude words (whole words, case-insensitive)."""
    haystack = _norm(title).casefold()
    wanted = [_norm(t).casefold() for t in job_titles if _norm(t)]
    if not any(t in haystack for t in wanted):
        return False
    for word in exclude:
        word = _norm(word).casefold()
        if word and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", haystack):
            return False
    return True


def region_unstated(job: Job) -> bool:
    return bool(_UNSTATED.match(_norm(job.location or "")))


def region_allowed(job: Job, allow_unstated: bool = True) -> bool:
    """Located in the Philippines, or remote and open to it, or from a source
    that only lists jobs for people in the Philippines."""
    if job.always_allowed:
        return True
    location = _norm(job.location or "")
    if _PH_LOCATION.search(location):
        return True
    if not job.remote:
        return False
    if region_unstated(job):
        return allow_unstated
    return bool(_OPEN_REGION.search(location))


def job_matches(job: Job, config: dict, now: datetime) -> bool:
    return (
        is_recent(job.posted_at, now)
        and title_matches(job.title, config["job_titles"], config["exclude"])
        and region_allowed(job, config["allow_unstated_region"])
    )
