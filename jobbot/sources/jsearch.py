"""JSearch (OpenWeb Ninja): Google for Jobs results, which include posts from
LinkedIn, Indeed, JobStreet and others. Used here for jobs located in the
Philippines.

Needs the OpenWeb Ninja API key (see api_key). One request per job title per
fetch, so the free plan's monthly quota is protected by min_interval_hours():
the bot only calls this source every few hours instead of every run.

The Indeed and LinkedIn sources use the same key, quota rule and job fields,
so they import the helpers below.
"""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timezone

from ..models import Job
from ..text import job_type_label, summarize

NAME = "JSearch"
URL = "https://api.openwebninja.com/jsearch/search"

DEFAULT_MONTHLY_REQUESTS = 200  # free plan
RESERVE = 0.9  # use at most 90% of the quota; the rest covers retries and dry runs
HOURS_PER_MONTH = 24 * 31

_PERIODS = {"HOUR": "hr", "DAY": "day", "WEEK": "wk", "MONTH": "mo", "YEAR": "yr"}


# The same post can come from JSearch and from the Indeed or LinkedIn source.
# These find the post's own number in a link so both get the same job id.
_INDEED_LINK = re.compile(r"indeed\.com/(?:.*[?&]jk=|job/(?:.*-)?)([0-9a-f]{16})\b")
_LINKEDIN_LINK = re.compile(r"linkedin\.com/jobs/view/(?:.*-)?(\d{6,})\b")


def api_key() -> str:
    """One OpenWeb Ninja key works for every API the account is subscribed to.
    JSEARCH_API_KEY is the older name and still works."""
    for name in ("OPENWEBNINJA_API_KEY", "JSEARCH_API_KEY"):
        key = os.environ.get(name, "").strip()
        if key:
            return key
    raise RuntimeError("OPENWEBNINJA_API_KEY (or JSEARCH_API_KEY) is not set")


def quota_interval_hours(config, section: str) -> int:
    """Hours to wait between fetches so a month of runs fits in the quota.
    `section` is the source's block in config.yml, which holds monthly_requests.
    monthly_requests: 0 means no limit: 0 is returned and every run fetches."""
    titles = max(1, len(config["job_titles"]))
    settings = config.get(section) or {}
    budget = int(settings.get("monthly_requests", DEFAULT_MONTHLY_REQUESTS))
    if budget <= 0:
        return 0
    return max(1, math.ceil(titles * HOURS_PER_MONTH / (budget * RESERVE)))


def search(url: str, params: dict) -> str:
    """One search request. Each page of each query counts as one request."""
    from . import http_get

    # These APIs search live and can take a while.
    return http_get(url, params=params, headers={"x-api-key": api_key()}, timeout=90)


def _settings(config) -> dict:
    return config.get("jsearch") or {}


def min_interval_hours(config) -> int:
    return quota_interval_hours(config, "jsearch")


def _posted_at(item: dict) -> datetime | None:
    if item.get("job_posted_at_timestamp"):
        return datetime.fromtimestamp(int(item["job_posted_at_timestamp"]), tz=timezone.utc)
    text = item.get("job_posted_at_datetime_utc")
    if text:
        parsed = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _job_id(item: dict, uid: str) -> str:
    links = [item.get("job_apply_link")] + [
        option.get("apply_link") for option in item.get("apply_options") or []
    ]
    for link in links:
        for prefix, pattern in (("indeed", _INDEED_LINK), ("linkedin", _LINKEDIN_LINK)):
            found = pattern.search(str(link or ""))
            if found:
                return f"{prefix}:{found.group(1)}"
    return f"jsearch:{uid}"


def _pay(item: dict) -> str | None:
    low, high = item.get("job_min_salary"), item.get("job_max_salary")
    if not low and not high:
        return None
    low, high = (low or high), (high or low)
    amount = f"{low:,.0f}" if low == high else f"{low:,.0f}–{high:,.0f}"
    currency = item.get("job_salary_currency") or ""
    period = _PERIODS.get(str(item.get("job_salary_period") or "").upper())
    return f"{currency} {amount}".strip() + (f"/{period}" if period else "")


def details(item: dict) -> dict:
    """Job type and summary, which JSearch, Indeed and LinkedIn name the same."""
    return {
        "job_type": job_type_label(item.get("job_employment_types") or item.get("job_employment_type")),
        "summary": summarize(item.get("job_description")),
    }


def _location(item: dict) -> str | None:
    # job_location is the text Google shows, e.g. "Philippines" or "Makati, Philippines".
    if item.get("job_location"):
        return " ".join(str(item["job_location"]).split())
    country = item.get("job_country") or ""
    if country.upper() == "PH":
        country = "Philippines"
    parts = [item.get("job_city"), item.get("job_state"), country]
    seen: list[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return ", ".join(seen) or None


def parse(raw: str) -> list[Job]:
    payload = json.loads(raw)
    if payload.get("status") not in (None, "OK"):
        raise ValueError(f"JSearch error: {payload.get('error') or payload.get('status')}")
    jobs = []
    for item in payload.get("data") or []:
        posted_at = _posted_at(item)
        url = item.get("job_apply_link") or item.get("job_google_link")
        # Without a posting time the 24-hour rule cannot be checked, so skip.
        # job_uid is short and stable; job_id is very long.
        uid = item.get("job_uid") or item.get("job_id")
        if not uid or not item.get("job_title") or not url or not posted_at:
            continue
        location = _location(item)
        publisher = (item.get("job_publisher") or "").strip()
        jobs.append(
            Job(
                id=_job_id(item, uid),
                title=" ".join(str(item["job_title"]).split()),
                company=(item.get("employer_name") or "").strip() or None,
                location=location,
                pay=_pay(item),
                posted_at=posted_at,
                url=url,
                source=f"{publisher} via JSearch" if publisher else NAME,
                # Some posts have no location at all. Those are treated as "region
                # not stated" (allow_unstated_region decides), not as on-site.
                remote=bool(item.get("job_is_remote")) or location is None,
                work_setup="Remote" if item.get("job_is_remote") else None,
                **details(item),
            )
        )
    return jobs


def fetch(config) -> list[Job]:
    api_key()  # fail before the loop if the key is missing
    country = str(_settings(config).get("country", "ph"))
    jobs: dict[str, Job] = {}
    for title in config["job_titles"]:
        raw = search(
            URL,
            {
                "query": title,
                "country": country,
                "date_posted": "today",
                "page": 1,
                "num_pages": 1,  # each page counts as one request
            },
        )
        for job in parse(raw):
            jobs.setdefault(job.id, job)
    return list(jobs.values())
