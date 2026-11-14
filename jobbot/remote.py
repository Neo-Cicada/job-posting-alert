"""The commands Worker (worker/): a Cloudflare Worker that answers Telegram
commands at once and keeps the subscribers and job titles.

Used only when WORKER_URL and WORKER_SECRET are set. The hourly run then reads
subscribers and titles from the Worker instead of asking Telegram for commands.
"""

from __future__ import annotations

import os

import requests

TIMEOUT = 30


class WorkerError(Exception):
    pass


class Worker:
    def __init__(self, url: str, secret: str):
        self.url = url.rstrip("/")
        self._secret = secret

    @property
    def webhook_url(self) -> str:
        return f"{self.url}/telegram"

    @property
    def secret(self) -> str:
        return self._secret

    def _call(self, method: str, body: dict | None = None) -> dict:
        try:
            response = requests.request(
                method,
                f"{self.url}/state",
                json=body,
                headers={"Authorization": f"Bearer {self._secret}"},
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise WorkerError(f"Worker request failed: {exc}".replace(self._secret, "***")) from None

    def pull(self) -> dict:
        """{"subscribers": {chat_id: joined}, "welcome_pending": [chat_id],
        "job_titles": [title], "seeded": bool}"""
        return self._call("GET")

    def push(self, **changes) -> None:
        """welcomed=[chat_id]  these people have had their first batch of jobs
        gone=[chat_id]        these people blocked the bot; remove them
        exclude=[word]        shown by /list
        seed={...}            titles and subscribers to copy in (first time only)"""
        self._call("POST", changes)


def from_env() -> Worker | None:
    url = os.environ.get("WORKER_URL", "").strip()
    secret = os.environ.get("WORKER_SECRET", "").strip()
    if not url and not secret:
        return None
    if not url or not secret:
        raise WorkerError("Set both WORKER_URL and WORKER_SECRET, or neither")
    if not url.startswith("https://"):
        raise WorkerError("WORKER_URL must start with https://")
    return Worker(url, secret)
