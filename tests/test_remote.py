"""The hourly run with the commands Worker. No network calls."""

from jobbot import remote
from jobbot.__main__ import connect_worker, main, pull_from_worker
from jobbot.config import load_config
from jobbot.state import State

from .conftest import make_job

CONFIG = "# my note\njob_titles:\n  - virtual assistant # keep\nexclude:\n  - senior\nsources: {}\n"


class FakeWorker:
    webhook_url = "https://bot.example/telegram"
    secret = "s3cret"

    def __init__(self, data=None, fail=False):
        self.data = data or {}
        self.fail = fail
        self.pushed = []

    def pull(self):
        if self.fail:
            raise remote.WorkerError("Worker request failed: down")
        return self.data

    def push(self, **changes):
        self.pushed.append(changes)


class Args:
    def __init__(self, tmp_path):
        self.config = tmp_path / "config.yml"
        self.state = tmp_path / "seen.json"
        self.config.write_text(CONFIG)


def test_worker_settings_come_from_the_environment(monkeypatch):
    import pytest

    monkeypatch.delenv("WORKER_URL", raising=False)
    monkeypatch.delenv("WORKER_SECRET", raising=False)
    assert remote.from_env() is None
    monkeypatch.setenv("WORKER_URL", "https://bot.example/")
    with pytest.raises(remote.WorkerError):  # only one of the two
        remote.from_env()
    monkeypatch.setenv("WORKER_SECRET", "s3cret")
    assert remote.from_env().webhook_url == "https://bot.example/telegram"
    monkeypatch.setenv("WORKER_URL", "http://bot.example")
    with pytest.raises(remote.WorkerError):
        remote.from_env()


def test_subscribers_and_titles_are_taken_from_the_worker(tmp_path):
    args = Args(tmp_path)
    config, state = load_config(args.config), State({"subscribers": {"1": "old"}})
    worker = FakeWorker({
        "subscribers": {"7": "2026-11-14T00:00:00+00:00"},
        "welcome_pending": ["7"],
        "job_titles": ["virtual assistant", "data entry"],
        "seeded": True,
    })
    pull_from_worker(worker, config, state, args)
    assert state.subscribers == {"7": "2026-11-14T00:00:00+00:00"}
    assert state.welcome_pending == ["7"]
    assert config["job_titles"] == ["virtual assistant", "data entry"]
    saved = args.config.read_text()
    assert "- data entry" in saved and "# my note" in saved and "# keep" in saved
    assert State.load(args.state).subscribers == state.subscribers


def test_titles_are_left_alone_until_the_worker_has_been_set_up(tmp_path):
    args = Args(tmp_path)
    config, state = load_config(args.config), State()
    pull_from_worker(FakeWorker({"subscribers": {}, "job_titles": [], "seeded": False}), config, state, args)
    assert config["job_titles"] == ["virtual assistant"]
    assert args.config.read_text() == CONFIG


def test_last_known_subscribers_are_used_if_the_worker_is_down(tmp_path):
    args = Args(tmp_path)
    config, state = load_config(args.config), State({"subscribers": {"1": "old"}})
    pull_from_worker(FakeWorker(fail=True), config, state, args)
    assert state.subscribers == {"1": "old"}
    assert config["job_titles"] == ["virtual assistant"]


def test_connect_copies_titles_and_subscribers_then_sets_the_webhook(tmp_path):
    args = Args(tmp_path)
    config, state = load_config(args.config), State({"subscribers": {"1": "old"}})
    worker = FakeWorker({"subscribers": {"1": "old"}, "job_titles": ["virtual assistant"]})

    class Bot:
        webhook = None

        def set_webhook(self, url, secret):
            Bot.webhook = (url, secret)

    assert connect_worker(Bot(), worker, config, state) == 0
    assert worker.pushed == [{
        "seed": {"job_titles": ["virtual assistant"], "subscribers": {"1": "old"}},
        "exclude": ["senior"],
    }]
    assert Bot.webhook == ("https://bot.example/telegram", "s3cret")
    assert connect_worker(Bot(), FakeWorker(fail=True), config, state) == 1


def test_a_run_with_the_worker_sends_the_first_batch_and_reports_back(tmp_path, monkeypatch, now):
    """The whole hourly run: no Telegram polling, subscribers from the Worker,
    first batch sent, and the Worker told who got it and who blocked the bot."""
    import jobbot.__main__ as app
    from jobbot.telegram import TelegramError

    args = Args(tmp_path)
    worker = FakeWorker({
        "subscribers": {"7": "t", "8": "t"}, "welcome_pending": ["7"],
        "job_titles": ["virtual assistant"], "seeded": True,
    })
    sent = []

    class Bot:
        def __init__(self, token):
            pass

        def send(self, chat_id, text):
            if chat_id == "8":
                raise TelegramError("blocked", code=403)
            sent.append((chat_id, text))

        def get_updates(self, wait=0):
            raise AssertionError("Telegram must not be polled when the Worker is on")

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setattr(app, "Telegram", Bot)
    monkeypatch.setattr(app.remote, "from_env", lambda: worker)
    monkeypatch.setattr(app, "load_env_file", lambda: None)
    monkeypatch.setattr(app, "fetch_all", lambda config, state, now: ([make_job()], [], 1))
    monkeypatch.setattr(app.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(app, "datetime", type("Clock", (), {"now": staticmethod(lambda tz=None: now)}))

    assert main(["--config", str(args.config), "--state", str(args.state)]) == 0
    assert [chat for chat, _ in sent] == ["7"]  # the one job, as a regular alert
    assert worker.pushed == [{"welcomed": ["7"], "gone": ["8"], "exclude": ["senior"]}]
    assert State.load(args.state).subscribers == {"7": "t"}


def test_scan_report_says_how_many_jobs_and_which_sources_were_skipped():
    from jobbot.__main__ import report_scan

    sent = []

    class Bot:
        def send(self, chat_id, text):
            sent.append((chat_id, text))

    state = State({"subscribers": {"7": "t"}})
    state.skipped_sources = ["JSearch", "Indeed"]
    report_scan(Bot(), state, "7")
    state.just_sent, state.skipped_sources = ["a", "b"], []
    report_scan(Bot(), state, "7")
    report_scan(Bot(), state, "999")  # not a subscriber: nothing is sent
    assert sent == [
        ("7", "Scan finished: no new jobs.\nNot searched this time (next check not due yet): JSearch, Indeed"),
        ("7", "Scan finished: 2 new job(s) sent."),
    ]


def test_no_jobs_notice_is_quiet_and_shows_philippine_time(now):
    from jobbot.__main__ import report_no_jobs

    sent = []

    class Bot:
        def send(self, chat_id, text, quiet=False):
            sent.append((chat_id, text, quiet))

    state = State({"subscribers": {"7": "t", "8": "t"}})
    state.skipped_sources = ["JSearch"]
    report_no_jobs(Bot(), state, now)  # 02:00 UTC is 10:00 AM in the Philippines
    assert sent == [
        (chat, "Checked at 10:00 AM (Philippine time): no new jobs.\n"
               "Not searched this time (next check not due yet): JSearch", True)
        for chat in ("7", "8")
    ]


def _run_main(tmp_path, monkeypatch, now, found, extra_config=""):
    """One hourly run without the Worker; returns the messages sent."""
    import jobbot.__main__ as app

    args = Args(tmp_path)
    args.config.write_text(CONFIG + extra_config)
    args.state.write_text('{"initialized": true, "subscribers": {"7": "t"}}')
    sent = []

    class Bot:
        def __init__(self, token):
            pass

        def send(self, chat_id, text, quiet=False):
            sent.append((text, quiet))

        def get_updates(self, wait=0):
            return []

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.delenv("NOTIFY_CHAT", raising=False)
    monkeypatch.setattr(app, "Telegram", Bot)
    monkeypatch.setattr(app.remote, "from_env", lambda: None)
    monkeypatch.setattr(app, "load_env_file", lambda: None)
    monkeypatch.setattr(app, "fetch_all", lambda config, state, now: (found, [], 1))
    monkeypatch.setattr(app.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(app, "datetime", type("Clock", (), {"now": staticmethod(lambda tz=None: now)}))
    assert main(["--config", str(args.config), "--state", str(args.state)]) == 0
    return sent


def test_run_with_no_new_jobs_says_so_only_when_switched_on(tmp_path, monkeypatch, now):
    assert _run_main(tmp_path, monkeypatch, now, []) == []
    sent = _run_main(tmp_path, monkeypatch, now, [], "notify_when_no_jobs: true\n")
    assert sent == [("Checked at 10:00 AM (Philippine time): no new jobs.", True)]


def test_run_that_sends_a_job_does_not_add_a_no_jobs_notice(tmp_path, monkeypatch, now):
    sent = _run_main(tmp_path, monkeypatch, now, [make_job()], "notify_when_no_jobs: true\n")
    assert len(sent) == 1 and sent[0][0].startswith("<b>Virtual Assistant</b>") and sent[0][1] is False
