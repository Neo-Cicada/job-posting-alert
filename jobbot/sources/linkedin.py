"""LinkedIn job search through OpenWeb Ninja's Real-Time LinkedIn Data API.

Searches jobs in one location ("Philippines" by default). Uses the same API key
as JSearch and the same quota rule: one request per job title per fetch, spaced
out to fit monthly_requests.

LinkedIn gives the posting date without a time, plus a label such as
"17 hours ago". The label is the more exact of the two, so it is used when the
time of the fetch is known.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from ..models import Job
from .jsearch import _pay, _posted_at, api_key, details, quota_interval_hours, search

NAME = "LinkedIn"
URL = "https://api.openwebninja.com/realtime-linkedin-data/search"

_AGO = re.compile(r"(\d+)\s+(minute|hour|day|week)s?\s+ago", re.I)


def _settings(config) -> dict:
    return config.get("linkedin") or {}


def min_interval_hours(config) -> int:
    return quota_interval_hours(config, "linkedin")


def _posted_from_label(item: dict, now: datetime | None) -> datetime | None:
    found = _AGO.search(str(item.get("job_posted_at_linkedin_label") or ""))
    if not found or now is None:
        return None
    return now - timedelta(**{found.group(2).lower() + "s": int(found.group(1))})


def _level(item: dict) -> str | None:
    level = str(item.get("job_seniority_level") or "").strip()
    return None if level.casefold() in ("", "not applicable") else level


def parse(raw: str, now: datetime | None = None) -> list[Job]:
    """`now` is the time of the fetch; without it only the posting date is used."""
    payload = json.loads(raw)
    if payload.get("status") not in (None, "OK"):
        raise ValueError(f"LinkedIn error: {payload.get('error') or payload.get('status')}")
    jobs = []
    for item in payload.get("data") or []:
        posted_at = _posted_from_label(item, now) or _posted_at(item)
        uid, url = item.get("job_uid"), item.get("job_apply_link")
        if not uid or not item.get("job_title") or not url or not posted_at:
            continue
        location = " ".join(str(item.get("job_location") or "").split()) or None
        jobs.append(
            Job(
                id=f"linkedin:{uid}",
                title=" ".join(str(item["job_title"]).split()),
                company=(item.get("employer_name") or "").strip() or None,
                location=location,
                pay=item.get("job_salary_string") or _pay(item),
                posted_at=posted_at,
                url=url,
                source=NAME,
                # LinkedIn rarely says whether a job is remote. A post with no
                # location follows allow_unstated_region instead of being dropped.
                remote=bool(item.get("job_is_remote")) or location is None,
                # Shown only when LinkedIn marks the job remote; otherwise unknown.
                work_setup="Remote" if item.get("job_is_remote") else None,
                level=_level(item),
                **details(item),
            )
        )
    return jobs


def fetch(config) -> list[Job]:
    api_key()  # fail before the loop if the key is missing
    location = str(_settings(config).get("location", "Philippines"))
    jobs: dict[str, Job] = {}
    for title in config["job_titles"]:
        raw = search(
            URL,
            {
                "query": title,
                "location": location,
                "date_posted": "today",  # LinkedIn's own last-24-hours filter
                "sort_by": "date",
                "page": 1,
                "num_pages": 1,  # each page (10 jobs) counts as one request
            },
        )
        for job in parse(raw, datetime.now(timezone.utc)):
            jobs.setdefault(job.id, job)
    return list(jobs.values())
