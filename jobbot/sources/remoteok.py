"""Remote OK public JSON API. Its terms ask for a link back to the Remote OK
URL and a mention of Remote OK as the source; every message includes both."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone

from ..models import Job
from ..text import summarize, top_tags

NAME = "Remote OK"
URL = "https://remoteok.com/api"


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _pay(low: int, high: int) -> str | None:
    if low <= 0 and high <= 0:
        return None
    low, high = (low or high), (high or low)
    text = f"${low:,}" if low == high else f"${low:,}–${high:,}"
    return text + ("/yr" if high >= 1000 else "")


def parse(raw: str) -> list[Job]:
    jobs = []
    for item in json.loads(raw):
        # The first element is a legal notice, not a job.
        if not isinstance(item, dict) or not item.get("id") or not item.get("position"):
            continue
        if item.get("epoch"):
            posted_at = datetime.fromtimestamp(int(item["epoch"]), tz=timezone.utc)
        else:
            posted_at = datetime.fromisoformat(item["date"]).astimezone(timezone.utc)
        jobs.append(
            Job(
                id=f"remoteok:{item['id']}",
                title=" ".join(html.unescape(str(item["position"])).split()),
                company=html.unescape(item.get("company") or "").strip() or None,
                location=(item.get("location") or "").strip() or None,
                pay=_pay(_int(item.get("salary_min")), _int(item.get("salary_max"))),
                posted_at=posted_at,
                url=item.get("url") or f"https://remoteok.com/remote-jobs/{item['id']}",
                source=NAME,
                remote=True,
                work_setup="Remote",
                tags=top_tags(item.get("tags")),
                summary=summarize(item.get("description")),
            )
        )
    return jobs


def fetch(config) -> list[Job]:
    from . import http_get

    return parse(http_get(URL))
