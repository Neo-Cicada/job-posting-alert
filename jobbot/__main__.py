"""Entry point: python -m jobbot [--dry-run]"""

from __future__ import annotations

import argparse
import html
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import remote
from .config import load_config, save_config
from .matching import job_matches, region_allowed, title_matches
from .models import Job
from .sources import SOURCES
from .state import State, post_key
from .telegram import Telegram, TelegramError, format_job, process_commands, time_ago

log = logging.getLogger("jobbot")

MAX_PER_RUN = 20
FIRST_RUN_LIMIT = 10
WELCOME_LIMIT = 10  # jobs a new subscriber gets straight away
FAILURES_BEFORE_WARNING = 3
PH_TIME = timezone(timedelta(hours=8))  # the Philippines has no daylight saving time


def fetch_all(
    config, state: State, now: datetime, sources=SOURCES
) -> tuple[list[Job], list[str], int]:
    """Fetch every enabled source. One failing source does not stop the others.
    Returns (jobs, sources that just hit the warning threshold, sources that worked)."""
    jobs: list[Job] = []
    warn: list[str] = []
    ok = 0
    for key, module in sources.items():
        if not config["sources"].get(key, False):
            log.info("%s: switched off in config.yml", module.NAME)
            continue
        # Sources with a request quota are fetched every few hours, not every run.
        interval = module.min_interval_hours(config) if hasattr(module, "min_interval_hours") else 0
        since = state.hours_since_fetch(key, now)
        if interval and since is not None and since < interval - 0.25:  # 15 min of schedule slack
            log.info(
                "%s: skipped, fetched %.1fh ago (runs every %dh to stay within its quota)",
                module.NAME, since, interval,
            )
            state.skipped_sources.append(module.NAME)
            ok += 1
            continue
        try:
            found = module.fetch(config)
        except Exception as exc:  # any failure in one source must not stop the run
            count = state.record_failure(key)
            log.error("%s failed (%d in a row): %s: %s", module.NAME, count, type(exc).__name__, exc)
            if count == FAILURES_BEFORE_WARNING:
                warn.append(module.NAME)
            continue
        state.record_success(key)
        state.last_fetch[key] = now.isoformat()
        ok += 1
        log.info("%s: %d jobs fetched", module.NAME, len(found))
        jobs.extend(found)
    return jobs, warn, ok


def by_priority(jobs: list[Job], config) -> list[Job]:
    """Jobs from the priority_sources in config.yml first, in the order listed
    there, then the rest; newest first within each group. A LinkedIn or Indeed
    post that came through JSearch counts as LinkedIn or Indeed."""
    order = [str(name).lower() for name in config.get("priority_sources") or []]

    def key(job: Job):
        board = job.id.split(":", 1)[0]
        rank = order.index(board) if board in order else len(order)
        return (rank, -job.posted_at.timestamp())

    return sorted(jobs, key=key)


def build_queue(
    jobs: list[Job], config, state: State, now: datetime, any_source_ok: bool = True
) -> list[Job]:
    """Jobs to send: held-back jobs from earlier runs and new matches, priority
    sources first and newest first (see by_priority). On the very first run
    only the first 10 new ones are kept and the rest are marked as seen."""
    fresh: dict[str, Job] = {}
    reposts = 0
    for job in jobs:
        if job.id in fresh or state.is_known(job.id) or not job_matches(job, config, now):
            continue
        if state.is_repost(job):  # same title and company as a job sent this week
            state.mark_seen(job.id, now)
            reposts += 1
            continue
        fresh[job.id] = job
    if reposts:
        log.info("Skipped %d reposted job(s)", reposts)
    new = by_priority(list(fresh.values()), config)

    # If every source failed, this is not the real first run yet.
    if not state.initialized and any_source_ok:
        for job in new[FIRST_RUN_LIMIT:]:
            state.mark_seen(job.id, now)
        if len(new) > FIRST_RUN_LIMIT:
            log.info(
                "First run: sending the %d newest of %d matches, the rest are marked as seen",
                FIRST_RUN_LIMIT,
                len(new),
            )
        new = new[:FIRST_RUN_LIMIT]
        state.initialized = True

    # Held-back jobs skip the 24-hour check, but not a title that was removed since.
    held = [
        j for j in state.pending if title_matches(j.title, config["job_titles"], config["exclude"])
    ]
    # Sorting before the one-per-post step means that when a job is on two
    # boards, the copy from the priority source is the one that is kept.
    return _one_per_post(by_priority(held, config) + new, state, now)


def _one_per_post(queue: list[Job], state: State, now: datetime) -> list[Job]:
    """Keep the first of jobs with the same title and company (one post on two
    job boards); the others are marked as seen."""
    kept: list[Job] = []
    keys: set[str] = set()
    for job in queue:
        key = post_key(job)
        if key and key in keys:
            state.mark_seen(job.id, now)
            continue
        if key:
            keys.add(key)
        kept.append(job)
    if len(kept) < len(queue):
        log.info("Skipped %d job(s) listed on more than one board", len(queue) - len(kept))
    return kept


def broadcast(telegram: Telegram, state: State, text: str, quiet: bool = False) -> int:
    """Send one message to every subscriber. Returns how many received it.
    Subscribers who blocked the bot are removed."""
    delivered = 0
    for chat_id in list(state.subscribers):
        try:
            if quiet:
                telegram.send(chat_id, text, quiet=True)
            else:
                telegram.send(chat_id, text)
            delivered += 1
        except TelegramError as exc:
            if exc.chat_gone:
                log.info("Removed a subscriber who blocked the bot")
                state.unsubscribe(chat_id)
            else:
                log.error("Could not send to a subscriber: %s", exc)
    return delivered


def deliver(queue: list[Job], telegram: Telegram, state: State, now: datetime, pause: float = 1.0) -> None:
    """Send up to MAX_PER_RUN jobs to every subscriber; keep the rest (and any
    that reached nobody) for the next run."""
    held_back = list(queue[MAX_PER_RUN:])
    sent = 0
    for job in queue[:MAX_PER_RUN]:
        if broadcast(telegram, state, format_job(job, now)) == 0:
            held_back.insert(0, job)
            continue
        state.mark_sent(job, now)
        state.just_sent.append(job.id)
        sent += 1
        time.sleep(pause)  # at most about one message a second per chat
    state.pending = held_back
    log.info("Sent %d jobs to %d subscriber(s), %d held back", sent, len(state.subscribers), len(held_back))
    if len(queue) > MAX_PER_RUN:
        over = len(queue) - MAX_PER_RUN
        broadcast(telegram, state, f"{over} more matching jobs held back; they will be sent on the next run.")


def _matches_now(job: Job, config) -> bool:
    return title_matches(job.title, config["job_titles"], config["exclude"]) and region_allowed(
        job, config["allow_unstated_region"]
    )


def send_welcomes(telegram: Telegram, config, state: State, now: datetime, pause: float = 1.0) -> None:
    """Send each new subscriber the most recent matching jobs, so they get
    something right away. Unlike regular alerts these can be older than 24
    hours (up to 14 days); each message shows how long ago it was posted."""
    for chat_id in list(state.welcome_pending):
        state.welcome_pending.remove(chat_id)
        if not state.is_subscribed(chat_id):
            continue
        already = len(state.just_sent)  # jobs this person just got as regular alerts
        jobs, posts = [], set()
        for job in by_priority(state.recent_jobs(), config):
            key = post_key(job) or job.id
            if job.id in state.just_sent or key in posts or not _matches_now(job, config):
                continue
            posts.add(key)  # the first batch must not repeat a post either
            jobs.append(job)
        jobs = jobs[: max(0, WELCOME_LIMIT - already)]
        try:
            if jobs:
                telegram.send(chat_id, f"Here are {len(jobs)} recent matching jobs to start with:")
                for job in jobs:
                    telegram.send(chat_id, format_job(job, now))
                    time.sleep(pause)
            elif not already:
                telegram.send(
                    chat_id,
                    "No matching jobs right now. You will get new ones as they are posted. "
                    "Use /add to add more job titles.",
                )
        except TelegramError as exc:
            log.error("Could not send the first batch to a new subscriber: %s", exc)
        log.info("Sent %d recent jobs to a new subscriber", len(jobs))


def print_dry_run(queue: list[Job], now: datetime) -> None:
    note = f" (first {MAX_PER_RUN} this run)" if len(queue) > MAX_PER_RUN else ""
    print(f"\n{len(queue)} job(s) would be sent{note}:\n")
    for job in queue:
        print(f"- {job.title}")
        print(f"    company: {job.company or '-'}")
        print(f"    region:  {job.location or 'not stated'}")
        print(f"    pay:     {job.pay or '-'}")
        print(f"    details: {' · '.join(x for x in (job.job_type, job.work_setup, job.level) if x) or '-'}")
        print(f"    tags:    {', '.join(job.tags) or '-'}")
        print(f"    summary: {job.summary or '-'}")
        print(f"    posted:  {time_ago(job.posted_at, now)} ({job.posted_at:%Y-%m-%d %H:%M} UTC)")
        print(f"    source:  {job.source}")
        print(f"    link:    {job.url}")


def load_env_file(path: Path = Path(".env")) -> None:
    """For local runs: read NAME=value lines from .env. Real environment
    variables win, so this changes nothing on GitHub Actions."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#") and value.strip():
            os.environ.setdefault(name.strip(), value.strip().strip("'\""))


def handle_commands(telegram: Telegram, config, state: State, args, wait: int = 0) -> None:
    now = datetime.now(timezone.utc)
    invite_code = os.environ.get("TELEGRAM_INVITE_CODE", "").strip()
    try:
        if process_commands(telegram, config, state, now, invite_code, wait):
            save_config(config, args.config)
            log.info("config.yml updated from Telegram commands")
    except TelegramError as exc:
        log.error("Could not process Telegram commands: %s", exc)
        if wait:
            time.sleep(5)
    # Save right away: Telegram hands each command over only once, so a run
    # that stops later must not lose a new subscriber.
    state.save(args.state)


def pull_from_worker(worker: remote.Worker, config, state: State, args) -> None:
    """With the commands Worker, subscribers and job titles come from it.
    If it cannot be reached, the copies from the last run are used."""
    try:
        data = worker.pull()
    except remote.WorkerError as exc:
        log.error("%s. Using the subscribers and titles from the last run.", exc)
        return
    state.subscribers = {str(k): str(v) for k, v in data.get("subscribers", {}).items()}
    state.welcome_pending = [str(c) for c in data.get("welcome_pending", [])]
    state.save(args.state)
    if not data.get("seeded"):
        log.warning("The Worker has no job titles yet. Run: python -m jobbot --connect-worker")
        return
    titles = [str(t) for t in data.get("job_titles", [])]
    if titles != list(config["job_titles"]):
        # Change the list in place, item by item, so the file keeps its comments.
        current = config["job_titles"]
        for index in reversed(range(len(current))):
            if current[index] not in titles:
                del current[index]
        current.extend(t for t in titles if t not in current)
        if list(current) != titles:  # same titles in another order
            current[:] = titles
        save_config(config, args.config)
        log.info("config.yml updated with the job titles from Telegram commands")


def report_to_worker(worker: remote.Worker, config, welcomed: list[str], gone: list[str]) -> None:
    try:
        worker.push(welcomed=welcomed, gone=gone, exclude=list(config["exclude"]))
    except remote.WorkerError as exc:
        # Nothing is lost: the next run reports again, and a first batch that is
        # sent twice only repeats a few jobs.
        log.error("%s", exc)


def connect_worker(telegram: Telegram, worker: remote.Worker, config, state: State) -> int:
    """One-time setup: copy the titles and subscribers to the Worker, then tell
    Telegram to send messages to it."""
    try:
        worker.push(
            seed={"job_titles": list(config["job_titles"]), "subscribers": dict(state.subscribers)},
            exclude=list(config["exclude"]),
        )
        data = worker.pull()
        telegram.set_webhook(worker.webhook_url, worker.secret)
    except (remote.WorkerError, TelegramError) as exc:
        log.error("%s", exc)
        return 1
    log.info(
        "Connected. The Worker has %d job title(s) and %d subscriber(s). "
        "Commands are now answered right away.",
        len(data.get("job_titles", [])), len(data.get("subscribers", {})),
    )
    return 0


def report_no_jobs(telegram: Telegram, state: State, now: datetime) -> None:
    """After an automatic check that found nothing, say so, so it is clear the
    bot is running. Sent without a sound. Switched on by notify_when_no_jobs."""
    checked = now.astimezone(PH_TIME).strftime("%I:%M %p").lstrip("0")
    text = f"Checked at {checked} (Philippine time): no new jobs."
    if state.skipped_sources:
        text += "\nNot searched this time (next check not due yet): " + ", ".join(state.skipped_sources)
    broadcast(telegram, state, html.escape(text), quiet=True)


def report_scan(telegram: Telegram, state: State, chat_id: str) -> None:
    """Tell the person who sent /scan how it went. New jobs speak for
    themselves, so this matters most when there were none."""
    if not state.is_subscribed(chat_id):
        return
    sent = len(state.just_sent)
    text = f"Scan finished: {sent} new job(s) sent." if sent else "Scan finished: no new jobs."
    if state.skipped_sources:
        text += "\nNot searched this time (next check not due yet): " + ", ".join(state.skipped_sources)
    try:
        telegram.send(chat_id, html.escape(text))
    except TelegramError as exc:
        log.error("Could not report the scan: %s", exc)


def check_jobs(telegram: Telegram | None, config, state: State, args) -> int:
    """Fetch, filter and send. Returns the exit code."""
    now = datetime.now(timezone.utc)
    if telegram and not state.subscribers:
        # Nobody to send to: skip fetching (saves API quota) and keep the
        # first run for when someone has subscribed.
        log.info("No subscribers yet. Send /start to the bot in Telegram.")
        return 0

    log.info("Job titles: %s", ", ".join(config["job_titles"]) or "(none)")
    jobs, warn, ok = fetch_all(config, state, now)
    state.remember_recent([j for j in jobs if _matches_now(j, config)], now)
    queue = build_queue(jobs, config, state, now, any_source_ok=ok > 0)

    if args.dry_run:
        print_dry_run(queue, now)
        return 0

    for name in warn:
        broadcast(
            telegram,
            state,
            f"⚠️ {name} has failed {FAILURES_BEFORE_WARNING} runs in a row. Check the bot's log.",
        )
    deliver(queue, telegram, state, now)
    state.prune(now)
    state.save(args.state)

    enabled = sum(1 for key in SOURCES if config["sources"].get(key, False))
    if enabled and ok == 0:
        log.error("Every enabled source failed")
        return 1
    return 0


def serve(telegram: Telegram, config, state: State, args) -> int:
    """Keep running: answer commands within seconds, check jobs every hour."""
    log.info("Bot is running. Commands are answered right away; jobs are checked every "
             "%d minutes. Press Ctrl+C to stop.", args.interval)
    next_check = 0.0
    try:
        while True:
            had_subscribers = bool(state.subscribers)
            handle_commands(telegram, config, state, args, wait=25)
            first_subscriber = not had_subscribers and bool(state.subscribers)
            state.just_sent, state.skipped_sources = [], []
            if time.monotonic() >= next_check or first_subscriber or state.scan_requested:
                state.scan_requested = False
                check_jobs(telegram, config, state, args)
                next_check = time.monotonic() + args.interval * 60
            if state.welcome_pending:
                send_welcomes(telegram, config, state, datetime.now(timezone.utc))
                state.save(args.state)
    except KeyboardInterrupt:
        state.save(args.state)
        log.info("Stopped.")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobbot", description="Send new job posts to Telegram.")
    parser.add_argument("--dry-run", action="store_true", help="print matches; send nothing, save nothing")
    parser.add_argument("--serve", action="store_true", help="keep running: answer commands at once, check jobs on a timer")
    parser.add_argument("--interval", type=int, default=60, help="minutes between job checks with --serve (default 60)")
    parser.add_argument("--connect-worker", action="store_true", help="one-time setup: send Telegram commands to the Worker at WORKER_URL")
    parser.add_argument("--disconnect-worker", action="store_true", help="stop sending Telegram commands to the Worker")
    parser.add_argument("--config", type=Path, default=Path("config.yml"))
    parser.add_argument("--state", type=Path, default=Path("seen.json"))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    load_env_file()
    config = load_config(args.config)
    state = State.load(args.state)

    if args.dry_run:
        return check_jobs(None, config, state, args)

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        log.error("TELEGRAM_BOT_TOKEN must be set (or use --dry-run)")
        return 2
    telegram = Telegram(token)
    try:
        worker = remote.from_env()
    except remote.WorkerError as exc:
        log.error("%s", exc)
        return 2

    if args.disconnect_worker:
        telegram.delete_webhook()
        log.info("Disconnected. Remove WORKER_URL and WORKER_SECRET to go back to hourly commands.")
        return 0
    if args.connect_worker:
        if not worker:
            log.error("WORKER_URL and WORKER_SECRET must be set")
            return 2
        return connect_worker(telegram, worker, config, state)
    if args.serve:
        if worker:
            log.error("--serve cannot be used with the Worker: the Worker already answers commands")
            return 2
        return serve(telegram, config, state, args)

    if worker:
        pull_from_worker(worker, config, state, args)
    else:
        handle_commands(telegram, config, state, args)
    subscribers, to_welcome = set(state.subscribers), list(state.welcome_pending)
    code = check_jobs(telegram, config, state, args)
    if state.welcome_pending:
        send_welcomes(telegram, config, state, datetime.now(timezone.utc))
        state.save(args.state)
    notify_chat = os.environ.get("NOTIFY_CHAT", "").strip()
    if notify_chat:
        report_scan(telegram, state, notify_chat)  # a /scan: only the person who asked is told
    elif config.get("notify_when_no_jobs") and not state.just_sent and not to_welcome:
        report_no_jobs(telegram, state, datetime.now(timezone.utc))
    if worker:
        welcomed = [c for c in to_welcome if c not in state.welcome_pending]
        gone = sorted(subscribers - set(state.subscribers))  # people who blocked the bot
        report_to_worker(worker, config, welcomed, gone)
    return code


if __name__ == "__main__":
    sys.exit(main())
