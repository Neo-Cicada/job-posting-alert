"""We Work Remotely RSS feed. Titles look like "Company: Job title" and the
allowed region is in a <region> tag ("Anywhere in the World", "USA Only", ...)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime

from ..models import Job
from ..text import job_type_label, summarize, top_tags

NAME = "We Work Remotely"
URL = "https://weworkremotely.com/remote-jobs.rss"


def _text(item: ET.Element, tag: str) -> str:
    return (item.findtext(tag) or "").strip()


# Every description opens with a "Headquarters: ... URL: ..." paragraph.
_HEADER = re.compile(r"^\s*<p>\s*<strong>Headquarters:.*?</p>", re.S)


def parse(raw: str) -> list[Job]:
    jobs = []
    for item in ET.fromstring(raw).iter("item"):
        full_title = _text(item, "title")
        link = _text(item, "link") or _text(item, "guid")
        pub_date = _text(item, "pubDate")
        if not full_title or not link or not pub_date:
            continue
        company, sep, title = full_title.partition(": ")
        if not sep:
            company, title = "", full_title
        # Country comes with a flag emoji in front; keep the words only.
        country = re.sub(r"^[^\w]+", "", _text(item, "country"))
        location = ", ".join(part for part in (_text(item, "region"), country) if part)
        jobs.append(
            Job(
                id=f"weworkremotely:{_text(item, 'guid') or link}",
                title=" ".join(title.split()),
                company=company.strip() or None,
                location=location or None,
                pay=None,  # the feed has no pay field
                posted_at=parsedate_to_datetime(pub_date).astimezone(timezone.utc),
                url=link,
                source=NAME,
                remote=True,
                job_type=job_type_label(_text(item, "type")),
                work_setup="Remote",
                tags=top_tags(_text(item, "skills")),
                summary=summarize(_HEADER.sub("", _text(item, "description"))),
            )
        )
    return jobs


def fetch(config) -> list[Job]:
    from . import http_get

    return parse(http_get(URL))
