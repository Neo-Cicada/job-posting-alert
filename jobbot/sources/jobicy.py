"""Jobicy remote jobs API: the 100 newest posts, worldwide.

Terms: credit Jobicy with a link to the job's Jobicy page, and start a new
pass no more than once an hour. Listings appear about 3 hours after posting.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone

from ..models import Job
from ..text import job_type_label, plain, summarize

NAME = "Jobicy"
URL = "https://jobicy.com/api/jobs"

_PERIODS = {"hourly": "hr", "daily": "day", "weekly": "wk", "monthly": "mo", "yearly": "yr"}


def min_interval_hours(config) -> int:
    return 2  # Jobicy asks for no more than one pass an hour


def _number(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0


def _pay(item: dict) -> str | None:
    low, high = _number(item.get("salaryMin")), _number(item.get("salaryMax"))
    if low <= 0 and high <= 0:
        return None
    low, high = (low or high), (high or low)
    amount = f"{low:,.0f}" if low == high else f"{low:,.0f}–{high:,.0f}"
    period = _PERIODS.get(str(item.get("salaryPeriod") or "").lower())
    return f"{item.get('salaryCurrency') or ''} {amount}".strip() + (f"/{period}" if period else "")


def _level(item: dict) -> str | None:
    level = plain(item.get("jobLevel"))
    return None if level.casefold() in ("", "any") else level


def parse(raw: str) -> list[Job]:
    jobs = []
    for item in json.loads(raw).get("jobs") or []:
        if not item.get("id") or not item.get("jobTitle") or not item.get("url") or not item.get("pubDate"):
            continue
        posted_at = datetime.fromisoformat(str(item["pubDate"]).replace("Z", "+00:00"))
        if posted_at.tzinfo is None:
            posted_at = posted_at.replace(tzinfo=timezone.utc)
        jobs.append(
            Job(
                id=f"jobicy:{item['id']}",
                title=" ".join(html.unescape(str(item["jobTitle"])).split()),
                company=html.unescape(item.get("companyName") or "").strip() or None,
                location=" ".join(html.unescape(item.get("jobGeo") or "").split()) or None,
                pay=_pay(item),
                posted_at=posted_at.astimezone(timezone.utc),
                url=item["url"],
                source=NAME,
                remote=True,
                job_type=job_type_label(item.get("jobType")),
                work_setup="Remote",
                level=_level(item),
                summary=summarize(item.get("jobExcerpt") or item.get("jobDescription")),
            )
        )
    return jobs


def fetch(config) -> list[Job]:
    from . import http_get

    return parse(http_get(URL, params={"count": 100}))
