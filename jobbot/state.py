"""seen.json: subscribers, sent job IDs, the held-back queue and per-source
failure counts."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .models import Job

SEEN_TTL = timedelta(days=7)
RECENT_TTL = timedelta(days=14)
RECENT_MAX = 100


def post_key(job: Job) -> str | None:
    """The same job from the same company, whatever its id: a repost, or one
    post on two job boards. None when there is no company to compare."""
    def clean(text: str) -> str:
        return " ".join(re.sub(r"[^\w]+", " ", text.casefold()).split())

    title, company = clean(job.title), clean(job.company or "")
    return f"{company}|{title}" if title and company else None


class State:
    def __init__(self, data: dict | None = None):
        data = data or {}
        self.initialized: bool = bool(data.get("initialized", False))
        self.seen: dict[str, str] = dict(data.get("seen", {}))  # job id -> ISO time marked
        self.pending: list[Job] = [Job.from_dict(j) for j in data.get("pending", [])]
        self.failures: dict[str, int] = dict(data.get("failures", {}))
        self.last_fetch: dict[str, str] = dict(data.get("last_fetch", {}))  # source -> ISO time
        # Telegram chat id -> ISO time joined. Chat ids only; no names are stored.
        self.subscribers: dict[str, str] = dict(data.get("subscribers", {}))
        # New subscribers who have not had their first batch of jobs yet.
        self.welcome_pending: list[str] = list(data.get("welcome_pending", []))
        # Matching jobs from the last 14 days, kept so a new subscriber can be
        # sent recent jobs straight away. job id -> job
        self.recent: dict[str, Job] = {
            j["id"]: Job.from_dict(j) for j in data.get("recent", [])
        }
        # Title and company of every job sent in the last 7 days -> ISO time sent.
        self.sent_posts: dict[str, str] = dict(data.get("sent_posts", {}))
        self.just_sent: list[str] = []  # job ids sent in this run; not saved
        self.skipped_sources: list[str] = []  # not due yet in this run; not saved
        self.scan_requested = False  # someone sent /scan; not saved

    @classmethod
    def load(cls, path: Path) -> "State":
        if not path.exists() or not path.read_text(encoding="utf-8").strip():
            return cls()
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        data = {
            "initialized": self.initialized,
            "subscribers": dict(sorted(self.subscribers.items())),
            "welcome_pending": self.welcome_pending,
            "failures": dict(sorted(self.failures.items())),
            "last_fetch": dict(sorted(self.last_fetch.items())),
            "pending": [j.to_dict() for j in self.pending],
            "recent": [j.to_dict() for j in self.recent_jobs()],
            "seen": dict(sorted(self.seen.items())),
            "sent_posts": dict(sorted(self.sent_posts.items())),
        }
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def is_subscribed(self, chat_id: str) -> bool:
        return str(chat_id) in self.subscribers

    def subscribe(self, chat_id: str, now: datetime) -> None:
        self.subscribers.setdefault(str(chat_id), now.isoformat())
        if str(chat_id) not in self.welcome_pending:
            self.welcome_pending.append(str(chat_id))

    def unsubscribe(self, chat_id: str) -> None:
        self.subscribers.pop(str(chat_id), None)
        if str(chat_id) in self.welcome_pending:
            self.welcome_pending.remove(str(chat_id))

    def recent_jobs(self) -> list[Job]:
        """Newest first."""
        return sorted(self.recent.values(), key=lambda j: j.posted_at, reverse=True)

    def remember_recent(self, jobs: list[Job], now: datetime) -> None:
        for job in jobs:
            self.recent[job.id] = job
        cutoff = now - RECENT_TTL
        kept = [j for j in self.recent_jobs() if j.posted_at >= cutoff][:RECENT_MAX]
        self.recent = {j.id: j for j in kept}

    def is_known(self, job_id: str) -> bool:
        return job_id in self.seen or any(j.id == job_id for j in self.pending)

    def mark_seen(self, job_id: str, now: datetime) -> None:
        self.seen[job_id] = now.isoformat()

    def is_repost(self, job: Job) -> bool:
        """A job with this title from this company was already sent."""
        return post_key(job) in self.sent_posts

    def mark_sent(self, job: Job, now: datetime) -> None:
        self.mark_seen(job.id, now)
        key = post_key(job)
        if key:
            # Keep the first time: a job that is reposted every day comes back
            # once a week instead of never.
            self.sent_posts.setdefault(key, now.isoformat())

    def prune(self, now: datetime) -> None:
        """Drop seen entries older than 7 days."""
        cutoff = now - SEEN_TTL

        def fresh(entries: dict[str, str]) -> dict[str, str]:
            return {k: ts for k, ts in entries.items() if datetime.fromisoformat(ts) >= cutoff}

        self.seen, self.sent_posts = fresh(self.seen), fresh(self.sent_posts)

    def hours_since_fetch(self, source: str, now: datetime) -> float | None:
        if source not in self.last_fetch:
            return None
        return (now - datetime.fromisoformat(self.last_fetch[source])).total_seconds() / 3600

    def record_failure(self, source: str) -> int:
        self.failures[source] = self.failures.get(source, 0) + 1
        return self.failures[source]

    def record_success(self, source: str) -> None:
        self.failures.pop(source, None)
