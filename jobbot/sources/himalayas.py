"""Himalayas remote jobs search API, filtered to jobs open to one country.

Terms: credit Himalayas with a link, and send people to the API's
applicationLink (not the employer's site). Both are met: the message names
Himalayas as the source and the link is applicationLink.

One request per job title per fetch, newest first, 20 results each.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from ..models import Job
from ..text import job_type_label, summarize

NAME = "Himalayas"
URL = "https://himalayas.app/jobs/api/search"

_PERIODS = {"hourly": "hr", "daily": "day", "weekly": "wk", "monthly": "mo", "annual": "yr"}


def min_interval_hours(config) -> int:
    return 3  # the feed moves slowly; no need to ask every hour


def _location(restrictions) -> str:
    """locationRestrictions is a list of countries; empty means worldwide."""
    countries = [str(c) for c in restrictions or []]
    if not countries:
        return "Worldwide"
    if "Philippines" in countries:  # keep it visible when the list is long
        countries.remove("Philippines")
        countries.insert(0, "Philippines")
    shown, extra = countries[:3], len(countries) - 3
    return ", ".join(shown) + (f" (+{extra} others)" if extra > 0 else "")


def _pay(item: dict) -> str | None:
    low, high = item.get("minSalary"), item.get("maxSalary")
    if not low and not high:
        return None
    low, high = (low or high), (high or low)
    amount = f"{low:,.0f}" if low == high else f"{low:,.0f}–{high:,.0f}"
    period = str(item.get("salaryPeriod") or "").lower()
    period = _PERIODS.get(period, period)
    return f"{item.get('currency') or ''} {amount}".strip() + (f"/{period}" if period else "")


def parse(raw: str) -> list[Job]:
    jobs = []
    for item in json.loads(raw).get("jobs") or []:
        url = item.get("applicationLink") or item.get("guid")
        if not item.get("guid") or not item.get("title") or not url or not item.get("pubDate"):
            continue
        jobs.append(
            Job(
                id=f"himalayas:{item['guid']}",
                title=" ".join(str(item["title"]).split()),
                company=(item.get("companyName") or "").strip() or None,
                location=_location(item.get("locationRestrictions")),
                pay=_pay(item),
                posted_at=datetime.fromtimestamp(int(item["pubDate"]), tz=timezone.utc),
                url=url,
                source=NAME,
                remote=True,
                job_type=job_type_label(item.get("employmentType")),
                work_setup="Remote",
                level=", ".join(str(s) for s in item.get("seniority") or []) or None,
                # "categories" are job-title slugs, not skills, so no tags here.
                summary=summarize(item.get("excerpt") or item.get("description")),
            )
        )
    return jobs


def fetch(config) -> list[Job]:
    from . import http_get

    country = str((config.get("himalayas") or {}).get("country", "PH"))
    jobs: dict[str, Job] = {}
    for title in config["job_titles"]:
        raw = http_get(URL, params={"q": title, "country": country, "sort": "recent"})
        for job in parse(raw):
            jobs.setdefault(job.id, job)
    return list(jobs.values())
