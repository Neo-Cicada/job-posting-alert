"""Indeed job search through OpenWeb Ninja's Real-Time Indeed Data API.

Searches one country's Indeed site (ph.indeed.com by default), so every result
is a job in that country. Uses the same API key as JSearch and the same quota
rule: one request per job title per fetch, spaced out to fit monthly_requests.
"""

from __future__ import annotations

import json
import re

from ..models import Job
from ..text import top_tags
from .jsearch import _pay, _posted_at, api_key, details, quota_interval_hours, search

NAME = "Indeed"
URL = "https://api.openwebninja.com/realtime-indeed-data/search"

_COUNTRIES = {"PH": "Philippines"}
# Indeed's attribute labels mix skills with things the message already says.
_NOT_TAGS = (
    "Full-time", "Part-time", "Contract", "Temporary", "Internship", "Permanent",
    "Remote", "Work from home", "Hybrid work", "Hybrid",
)


def _settings(config) -> dict:
    return config.get("indeed") or {}


def min_interval_hours(config) -> int:
    return quota_interval_hours(config, "indeed")


def _location(item: dict) -> str | None:
    """Indeed gives only the city ("Cebu City") or "Work from Home", so the
    country is added to let the region rule see where the job is."""
    text = " ".join(str(item.get("job_location") or "").split())
    code = str(item.get("job_country") or "").upper()
    country = _COUNTRIES.get(code, code)
    if not text:
        return country or None
    if not country or re.search(rf"\b{re.escape(country)}\b", text, re.I):
        return text
    return f"{text}, {country}"


def _work_setup(item: dict) -> str | None:
    """Indeed's remote flag misses some remote jobs, so "not remote" is not
    reported as on-site."""
    if item.get("job_is_remote") or re.search(r"work from home|remote", str(item.get("job_location")), re.I):
        return "Remote"
    return "Hybrid" if item.get("job_indeed_is_hybrid") else None


def _level(item: dict) -> str | None:
    levels = [str(x.get("label") if isinstance(x, dict) else x) for x in item.get("job_indeed_experience_levels") or []]
    return ", ".join(x for x in levels if x and x != "None") or None


def _tags(item: dict) -> list[str]:
    labels = [a.get("label") for a in item.get("job_indeed_attributes") or [] if isinstance(a, dict)]
    return top_tags(labels, skip=_NOT_TAGS)


def parse(raw: str) -> list[Job]:
    payload = json.loads(raw)
    if payload.get("status") not in (None, "OK"):
        raise ValueError(f"Indeed error: {payload.get('error') or payload.get('status')}")
    jobs = []
    for item in payload.get("data") or []:
        posted_at = _posted_at(item)
        uid, url = item.get("job_uid"), item.get("job_apply_link")
        if not uid or not item.get("job_title") or not url or not posted_at:
            continue
        if url.startswith("http://") and "indeed.com/" in url:
            url = "https://" + url[len("http://"):]
        jobs.append(
            Job(
                id=f"indeed:{uid}",
                title=" ".join(str(item["job_title"]).split()),
                company=(item.get("employer_name") or "").strip() or None,
                location=_location(item),
                pay=item.get("job_salary_string") or _pay(item),
                posted_at=posted_at,
                url=url,
                source=NAME,
                remote=bool(item.get("job_is_remote")),
                work_setup=_work_setup(item),
                level=_level(item),
                tags=_tags(item),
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
                "num_pages": 1,  # each page (10 jobs) counts as one request
            },
        )
        for job in parse(raw):
            jobs.setdefault(job.id, job)
    return list(jobs.values())
