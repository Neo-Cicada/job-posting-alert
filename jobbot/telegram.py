"""Telegram: sending messages and handling /add, /remove, /list."""

from __future__ import annotations

import html
import logging
import time
from datetime import datetime

import requests

from .matching import region_unstated
from .models import Job

log = logging.getLogger(__name__)

USAGE = (
    "Commands:\n"
    "/add <title> - add a job title\n"
    "/remove <title> - remove a job title\n"
    "/list - show job titles\n"
    "/scan - check for new jobs now\n"
    "/stop - stop getting alerts"
)


class TelegramError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code

    @property
    def chat_gone(self) -> bool:
        """The person blocked the bot or the chat no longer exists."""
        text = str(self).lower()
        return self.code == 403 or (self.code == 400 and "chat not found" in text)


class Telegram:
    def __init__(self, token: str):
        self._token = token

    def _call(
        self, method: str, payload: dict, retry: bool = True, http_timeout: int = 30
    ) -> dict | list:
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        try:
            response = requests.post(url, json=payload, timeout=http_timeout)
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            # The exception text can contain the URL, and the URL contains the token.
            reason = str(exc).replace(self._token, "***")
            raise TelegramError(f"{method} failed: {reason}") from None
        if data.get("ok"):
            return data["result"]
        retry_after = (data.get("parameters") or {}).get("retry_after")
        if retry and retry_after and retry_after <= 60:
            time.sleep(retry_after + 1)
            return self._call(method, payload, retry=False)
        raise TelegramError(
            f"{method} failed: {data.get('error_code')} {data.get('description')}",
            code=data.get("error_code"),
        )

    def send(self, chat_id: str, text: str, quiet: bool = False) -> None:
        """quiet=True delivers the message without a sound or vibration."""
        self._call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "disable_notification": quiet,
            },
        )
        time.sleep(0.05)  # stay under Telegram's overall rate limit

    def get_updates(self, wait: int = 0) -> list[dict]:
        """wait > 0 keeps the request open up to that many seconds for a new message."""
        return self._call(
            "getUpdates",
            {"timeout": wait, "allowed_updates": ["message"]},
            http_timeout=wait + 30,
        )

    def set_webhook(self, url: str, secret: str) -> None:
        """Have Telegram send every message to `url` the moment it arrives.
        Messages that were waiting are sent there too."""
        self._call(
            "setWebhook", {"url": url, "secret_token": secret, "allowed_updates": ["message"]}
        )

    def delete_webhook(self) -> None:
        self._call("deleteWebhook", {})

    def confirm_updates(self, last_update_id: int) -> None:
        """Tell Telegram everything up to last_update_id is handled."""
        self._call("getUpdates", {"offset": last_update_id + 1, "timeout": 0, "limit": 1})


def time_ago(posted_at: datetime, now: datetime) -> str:
    minutes = max(0, int((now - posted_at).total_seconds() // 60))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours}h ago"
    return f"{hours // 24}d ago"


def format_job(job: Job, now: datetime) -> str:
    esc = html.escape
    lines = [f"<b>{esc(job.title)}</b>"]
    if job.company:
        lines.append(esc(job.company))
    if job.pay:
        lines.append(f"Pay: {esc(job.pay)}")
    facts = [fact for fact in (job.job_type, job.work_setup, job.level) if fact]
    if facts:
        lines.append(esc(" · ".join(facts)))
    if not job.always_allowed:
        region = "not stated" if region_unstated(job) else job.location
        lines.append(f"Region: {esc(region)}")
    if job.tags:
        lines.append(f"Tags: {esc(', '.join(job.tags))}")
    if job.summary:
        lines.append(f"<i>{esc(job.summary, quote=False)}</i>")
    lines.append(f"Posted {time_ago(job.posted_at, now)} · {esc(job.source)}")
    lines.append(esc(job.url))
    return "\n".join(lines)


def _find(items: list[str], wanted: str) -> int | None:
    for i, item in enumerate(items):
        if item.strip().casefold() == wanted.casefold():
            return i
    return None


def _titles_text(config) -> str:
    titles = config["job_titles"]
    if not titles:
        return "No job titles yet. Add one with /add <title>"
    reply = "Job titles:\n" + "\n".join(f"• {html.escape(t)}" for t in titles)
    if config["exclude"]:
        reply += "\n\nExcluded words:\n" + "\n".join(
            f"• {html.escape(w)}" for w in config["exclude"]
        )
    return reply


def handle_command(
    text: str, chat_id: str, config, state, now: datetime, invite_code: str = ""
) -> tuple[str | None, bool]:
    """Apply one command. Returns (reply, config_changed).
    reply is None when the text is not a command.

    Anyone who sends /start becomes a subscriber. Subscribers all get the same
    alerts and share one list of job titles. If invite_code is set, /start
    only works with that code: /start <code>."""
    text = text.strip()
    if not text.startswith("/"):
        return None, False
    command, _, arg = text.partition(" ")
    command = command.split("@")[0].lower()  # "/add@my_bot" -> "/add"
    arg = " ".join(arg.split())
    titles = config["job_titles"]
    esc = html.escape

    if command == "/start":
        if state.is_subscribed(chat_id):
            return "You are already subscribed.\n\n" + esc(USAGE), False
        if invite_code and arg != invite_code:
            return "This bot needs an invite code. Send: /start <code>", False
        state.subscribe(chat_id, now)
        return (
            "You are subscribed. You will get a few recent jobs now, then new "
            "matching jobs as they are posted (checked every hour). Commands are "
            "answered on the next hourly check.\n\n"
            + _titles_text(config) + "\n\n" + esc(USAGE)
        ), False

    if not state.is_subscribed(chat_id):
        return "Send /start to subscribe to job alerts.", False

    if command == "/stop":
        state.unsubscribe(chat_id)
        return "You are unsubscribed. Send /start to subscribe again.", False

    if command == "/list":
        return _titles_text(config), False

    if command == "/scan":
        # Without the Worker, commands are read at the start of a job check, so
        # the check that follows is the scan. `--serve` checks for the flag.
        state.scan_requested = True
        return "Scanning now. New jobs will arrive shortly if there are any.", False

    if command == "/add":
        if not arg:
            return "Usage: /add <title>", False
        if _find(titles, arg) is not None:
            return f"Already in the list: {esc(arg)}", False
        titles.append(arg)
        return f"Added: {esc(arg)}", True

    if command == "/remove":
        if not arg:
            return "Usage: /remove <title>", False
        index = _find(titles, arg)
        if index is None:
            return f"Not in the list: {esc(arg)}", False
        removed = titles.pop(index)
        return f"Removed: {esc(removed)}", True

    return esc(USAGE), False


def process_commands(
    telegram: Telegram, config, state, now: datetime, invite_code: str = "", wait: int = 0
) -> bool:
    """Read waiting commands, apply them and reply. Returns True if config changed."""
    updates = telegram.get_updates(wait) if wait else telegram.get_updates()
    changed = False
    for update in updates:
        message = update.get("message") or {}
        chat_id = str((message.get("chat") or {}).get("id", ""))
        if not chat_id:
            continue
        reply, did_change = handle_command(
            message.get("text") or "", chat_id, config, state, now, invite_code
        )
        changed = changed or did_change
        if reply:
            try:
                telegram.send(chat_id, reply)
            except TelegramError as exc:
                log.error("Could not reply to a command: %s", exc)
    if updates:
        telegram.confirm_updates(max(u["update_id"] for u in updates))
    return changed
