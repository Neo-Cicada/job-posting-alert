"""Queueing, the 20-message cap, first run, seen.json, failures, commands."""

from datetime import timedelta

from jobbot.__main__ import MAX_PER_RUN, build_queue, deliver, fetch_all
from jobbot.config import load_config, save_config
from jobbot.state import State
from jobbot.telegram import TelegramError, format_job, handle_command, process_commands

from .conftest import NOW, make_job


class FakeTelegram:
    def __init__(self, updates=(), fail_on=(), blocked=()):
        self.sent, self.updates, self.confirmed = [], list(updates), None
        self.fail_on, self.blocked = set(fail_on), set(blocked)

    def send(self, chat_id, text):
        if chat_id in self.blocked:
            raise TelegramError("Forbidden: bot was blocked by the user", code=403)
        if any(marker in text for marker in self.fail_on):
            raise TelegramError("boom")
        self.sent.append((chat_id, text))

    def texts(self, chat_id="111"):
        return [text for cid, text in self.sent if cid == chat_id]

    def get_updates(self):
        return self.updates

    def confirm_updates(self, last_id):
        self.confirmed = last_id


def jobs(n, now):
    return [make_job(id=f"test:{i}", title=f"Virtual Assistant {i}", posted_at=now - timedelta(minutes=i)) for i in range(n)]


def started(*chat_ids):
    state = State()
    state.initialized = True
    for chat_id in chat_ids or ("111",):
        state.subscribe(chat_id, NOW)
    return state


def test_first_run_sends_10_newest_and_marks_the_rest_seen(now, config):
    state = State()
    queue = build_queue(jobs(25, now), config, state, now)
    assert [j.id for j in queue] == [f"test:{i}" for i in range(10)]
    assert len(state.seen) == 15 and state.initialized


def test_first_run_waits_if_every_source_failed(now, config):
    state = State()
    assert build_queue([], config, state, now, any_source_ok=False) == []
    assert not state.initialized


def test_cap_of_20_then_rest_next_run(now, config):
    state, tg = started(), FakeTelegram()
    deliver(build_queue(jobs(25, now), config, state, now), tg, state, now, pause=0)
    assert len(tg.sent) == MAX_PER_RUN + 1
    assert tg.texts()[-1].startswith("5 more matching jobs held back")
    assert len(state.seen) == 20 and len(state.pending) == 5

    # Next run: same jobs still in the feeds, and now older than 24 hours.
    later, tg2 = now + timedelta(hours=25), FakeTelegram()
    deliver(build_queue(jobs(25, now), config, state, later), tg2, state, later, pause=0)
    assert len(tg2.sent) == 5 and state.pending == []


def test_no_repeats(now, config):
    state, tg = started(), FakeTelegram()
    deliver(build_queue(jobs(3, now), config, state, now), tg, state, now, pause=0)
    assert build_queue(jobs(3, now), config, state, now) == []


def test_failed_send_is_retried_next_run(now, config):
    state, tg = started(), FakeTelegram(fail_on=["Virtual Assistant 1"])
    deliver(build_queue(jobs(3, now), config, state, now), tg, state, now, pause=0)
    assert len(tg.sent) == 2 and [j.id for j in state.pending] == ["test:1"]


def test_seen_entries_older_than_7_days_are_dropped(now, tmp_path):
    state = State()
    state.mark_seen("old", now - timedelta(days=8))
    state.mark_seen("new", now - timedelta(days=6))
    state.prune(now)
    assert list(state.seen) == ["new"]
    state.pending = [make_job()]
    state.save(tmp_path / "seen.json")
    loaded = State.load(tmp_path / "seen.json")
    assert loaded.seen == state.seen and loaded.pending == state.pending


class Good:
    NAME = "Good"

    @staticmethod
    def fetch(config):
        return [make_job()]


class Bad:
    NAME = "Bad"

    @staticmethod
    def fetch(config):
        raise RuntimeError("site down")


def test_one_source_failing_does_not_stop_the_others_and_warns_on_third(now, config):
    config["sources"] = {"good": True, "bad": True}
    state, sources = State(), {"bad": Bad, "good": Good}
    warnings = []
    for _ in range(4):
        found, warn, ok = fetch_all(config, state, now, sources)
        assert len(found) == 1 and ok == 1
        warnings.append(warn)
    assert warnings == [[], [], ["Bad"], []]  # warned once, on the third failure
    sources["bad"] = Good
    fetch_all(config, state, now, sources)
    assert state.failures == {}


def test_source_switched_off_is_not_fetched(now, config):
    config["sources"] = {"good": True, "bad": False}
    found, warn, ok = fetch_all(config, State(), now, {"bad": Bad, "good": Good})
    assert ok == 1 and warn == []


def test_message_format(now):
    job = make_job(title="VA <urgent>", pay="$5/hr", posted_at=now - timedelta(hours=3))
    assert format_job(job, now) == (
        "<b>VA &lt;urgent&gt;</b>\nAcme\nPay: $5/hr\nRegion: Anywhere in the World\n"
        "Posted 3h ago · Test\nhttps://example.com/job/1"
    )
    assert "Region: not stated" in format_job(make_job(location=None), now)
    assert "Pay:" not in format_job(make_job(), now)


def test_every_subscriber_gets_every_job(now, config):
    state, tg = started("111", "222"), FakeTelegram()
    deliver(build_queue(jobs(3, now), config, state, now), tg, state, now, pause=0)
    assert len(tg.texts("111")) == 3 and tg.texts("111") == tg.texts("222")
    assert len(state.seen) == 3


def test_subscriber_who_blocked_the_bot_is_removed(now, config):
    state, tg = started("111", "222"), FakeTelegram(blocked=["222"])
    deliver(build_queue(jobs(2, now), config, state, now), tg, state, now, pause=0)
    assert list(state.subscribers) == ["111"]
    assert len(tg.texts("111")) == 2 and state.pending == []


def cmd(text, config, state, chat_id="111", invite_code=""):
    return handle_command(text, chat_id, config, state, NOW, invite_code)


def test_start_and_stop(config):
    state = State()
    assert cmd("/list", config, state) == ("Send /start to subscribe to job alerts.", False)
    assert cmd("/add hacker", config, state)[1] is False and "hacker" not in config["job_titles"]
    reply, _ = cmd("/start", config, state)
    assert reply.startswith("You are subscribed") and state.is_subscribed("111")
    assert cmd("/start", config, state)[0].startswith("You are already subscribed")
    assert cmd("/stop", config, state)[0].startswith("You are unsubscribed")
    assert not state.is_subscribed("111")


def test_invite_code(config):
    state = State()
    assert "invite code" in cmd("/start", config, state, invite_code="s3cret")[0]
    assert "invite code" in cmd("/start wrong", config, state, invite_code="s3cret")[0]
    assert not state.subscribers
    assert cmd("/start s3cret", config, state, invite_code="s3cret")[0].startswith("You are subscribed")
    assert state.is_subscribed("111")


def test_commands(config):
    state = started()
    assert cmd("/add Data Entry", config, state) == ("Added: Data Entry", True)
    assert cmd("/add data entry", config, state) == ("Already in the list: data entry", False)
    assert cmd("/remove DATA ENTRY", config, state) == ("Removed: Data Entry", True)
    assert cmd("/remove nope", config, state) == ("Not in the list: nope", False)
    assert cmd("/add", config, state) == ("Usage: /add <title>", False)
    reply, changed = cmd("/list@my_bot", config, state)
    assert "virtual assistant" in reply and not changed
    assert cmd("hello", config, state) == (None, False)


def test_process_commands_from_two_people(now, config):
    updates = [
        {"update_id": 5, "message": {"chat": {"id": 999}, "text": "/add hacker"}},
        {"update_id": 6, "message": {"chat": {"id": 111}, "text": "/start"}},
        {"update_id": 7, "message": {"chat": {"id": 111}, "text": "/add bookkeeper"}},
    ]
    state, tg = State(), FakeTelegram(updates)
    assert process_commands(tg, config, state, now) is True
    assert config["job_titles"] == ["virtual assistant", "customer support", "bookkeeper"]
    assert tg.texts("999") == ["Send /start to subscribe to job alerts."]
    assert tg.texts("111")[-1] == "Added: bookkeeper" and tg.confirmed == 7
    assert list(state.subscribers) == ["111"]


def test_subscribers_are_saved(now, tmp_path):
    state = started("111", "222")
    state.save(tmp_path / "seen.json")
    assert list(State.load(tmp_path / "seen.json").subscribers) == ["111", "222"]


def test_config_save_keeps_comments(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text("# my note\njob_titles:\n  - virtual assistant\nexclude: []\nsources:\n  remoteok: true\n")
    config = load_config(path)
    cmd("/add bookkeeper", config, started())
    save_config(config, path)
    text = path.read_text()
    assert "# my note" in text and "- bookkeeper" in text
    assert load_config(path)["job_titles"] == ["virtual assistant", "bookkeeper"]


class Metered(Good):
    NAME = "Metered"
    calls = 0

    @staticmethod
    def min_interval_hours(config):
        return 9

    @staticmethod
    def fetch(config):
        Metered.calls += 1
        return [make_job()]


def test_source_with_a_quota_is_fetched_only_every_few_hours(now, config):
    config["sources"] = {"metered": True}
    state, sources = State(), {"metered": Metered}
    Metered.calls = 0
    for hour in range(19):  # hourly runs for 18 hours
        found, warn, ok = fetch_all(config, state, now + timedelta(hours=hour), sources)
        assert ok == 1
    assert Metered.calls == 3  # at hours 0, 9 and 18


def test_env_file_is_loaded_without_overriding_real_variables(tmp_path, monkeypatch):
    import os

    from jobbot.__main__ import load_env_file

    env = tmp_path / ".env"
    env.write_text("# note\nJOBBOT_TEST_A=from-file\nJOBBOT_TEST_B=from-file\nJOBBOT_TEST_C=\n")
    monkeypatch.setenv("JOBBOT_TEST_A", "real")
    monkeypatch.delenv("JOBBOT_TEST_B", raising=False)
    load_env_file(env)
    assert os.environ["JOBBOT_TEST_A"] == "real"
    assert os.environ.pop("JOBBOT_TEST_B") == "from-file"
    assert "JOBBOT_TEST_C" not in os.environ


# --- first batch for a new subscriber --------------------------------------

def old_jobs(n, now, start_days=1):
    return [
        make_job(id=f"old:{i}", title=f"Virtual Assistant old {i}", posted_at=now - timedelta(days=start_days, hours=i))
        for i in range(n)
    ]


def test_new_subscriber_gets_up_to_10_recent_jobs_even_if_older_than_24h(now, config):
    from jobbot.__main__ import send_welcomes

    state = started("111")  # 111 joined earlier and is not waiting for a first batch
    state.welcome_pending = []
    state.remember_recent(old_jobs(15, now), now)
    state.mark_seen("old:0", now)  # already sent to 111 earlier; still fine for a newcomer
    state.subscribe("222", now)
    tg = FakeTelegram()
    send_welcomes(tg, config, state, now, pause=0)
    texts = tg.texts("222")
    assert texts[0] == "Here are 10 recent matching jobs to start with:"
    assert len(texts) == 11 and "Virtual Assistant old 0" in texts[1]
    assert tg.texts("111") == [] and state.welcome_pending == []


def test_first_batch_does_not_repeat_jobs_just_sent_as_alerts(now, config):
    from jobbot.__main__ import send_welcomes

    state, tg = started("111"), FakeTelegram()
    fresh = jobs(4, now)
    state.remember_recent(fresh + old_jobs(15, now), now)
    deliver(build_queue(fresh, config, state, now), tg, state, now, pause=0)
    send_welcomes(tg, config, state, now, pause=0)
    texts = tg.texts("111")
    assert len(texts) == 4 + 1 + 6  # 4 alerts, intro, 6 older jobs = 10 jobs in total
    assert len(set(texts)) == len(texts)


def test_first_batch_follows_current_titles_and_handles_no_jobs(now, config):
    from jobbot.__main__ import send_welcomes

    state, tg = started("111"), FakeTelegram()
    state.remember_recent(old_jobs(3, now), now)
    config["job_titles"] = ["bookkeeper"]
    send_welcomes(tg, config, state, now, pause=0)
    assert len(tg.texts("111")) == 1 and tg.texts("111")[0].startswith("No matching jobs right now")


def test_recent_cache_drops_jobs_older_than_14_days_and_is_saved(now, tmp_path):
    state = State()
    kept = [make_job(id=f"k:{i}", posted_at=now - timedelta(days=13, hours=i)) for i in range(2)]
    too_old = [make_job(id="x:0", posted_at=now - timedelta(days=15))]
    state.remember_recent(kept + too_old, now)
    assert sorted(state.recent) == ["k:0", "k:1"]
    state.save(tmp_path / "seen.json")
    assert sorted(State.load(tmp_path / "seen.json").recent) == ["k:0", "k:1"]


# --- reposts and one post on two boards ---------------------------------------

def test_repost_with_a_new_id_is_not_sent_again(now, config):
    state = State({"initialized": True, "subscribers": {"1": "t"}})
    first = make_job(id="indeed:1", title="Virtual Assistant", company="Acme Inc.")
    deliver(build_queue([first], config, state, now), FakeTelegram(), state, now, pause=0)

    later = now + timedelta(hours=5)
    repost = make_job(id="indeed:2", title="virtual  assistant", company="ACME, Inc", posted_at=later)
    other = make_job(id="indeed:3", title="Virtual Assistant", company="Other Co", posted_at=later)
    queue = build_queue([repost, other], config, state, later)
    assert [j.id for j in queue] == ["indeed:3"]  # same title at another company is a different job
    assert state.is_known("indeed:2")


def test_one_post_on_two_boards_is_sent_once(now, config):
    state = State({"initialized": True})
    a = make_job(id="indeed:1", title="Virtual Assistant", company="Acme")
    b = make_job(id="linkedin:9", title="Virtual Assistant", company="Acme", posted_at=now - timedelta(hours=1))
    no_company = [make_job(id=f"x:{i}", company=None) for i in range(2)]
    queue = build_queue([a, b] + no_company, config, state, now)
    assert sorted(j.id for j in queue) == ["indeed:1", "x:0", "x:1"]  # no company: never merged
    assert state.is_known("linkedin:9")


def test_a_reposted_job_can_come_back_after_7_days(now, config, tmp_path):
    state = State({"initialized": True, "subscribers": {"1": "t"}})
    deliver(build_queue([make_job(id="a:1")], config, state, now), FakeTelegram(), state, now, pause=0)
    state.save(tmp_path / "seen.json")
    state = State.load(tmp_path / "seen.json")
    assert state.is_repost(make_job(id="a:2"))
    state.prune(now + timedelta(days=8))
    assert not state.is_repost(make_job(id="a:2"))


# --- extra details in the message ----------------------------------------------

def test_message_with_all_details(now):
    job = make_job(
        title="Cloud Engineer", pay="PHP 80,000 a month", location="Makati, Philippines",
        posted_at=now - timedelta(hours=5), source="LinkedIn",
        job_type="Full-time", work_setup="Hybrid", level="Mid-Senior level",
        tags=["AWS", "C++ & <Go>"], summary="We're hiring an engineer for R&D <platform>…",
    )
    assert format_job(job, now) == (
        "<b>Cloud Engineer</b>\nAcme\nPay: PHP 80,000 a month\n"
        "Full-time · Hybrid · Mid-Senior level\n"
        "Region: Makati, Philippines\n"
        "Tags: AWS, C++ &amp; &lt;Go&gt;\n"
        "<i>We're hiring an engineer for R&amp;D &lt;platform&gt;…</i>\n"
        "Posted 5h ago · LinkedIn\nhttps://example.com/job/1"
    )
    only_type = format_job(make_job(job_type="Contract"), now)
    assert "\nContract\n" in only_type and "Tags:" not in only_type and "<i>" not in only_type


def test_jobs_saved_before_the_details_existed_still_load(now, tmp_path):
    from jobbot.models import Job

    old = make_job().to_dict()
    for key in ("job_type", "work_setup", "level", "tags", "summary"):
        del old[key]
    job = Job.from_dict(old)
    assert (job.job_type, job.tags, job.summary) == (None, [], None)

    state = State()
    state.pending = [make_job(tags=["a"], summary="s", job_type="Full-time")]
    state.save(tmp_path / "seen.json")
    loaded = State.load(tmp_path / "seen.json").pending[0]
    assert (loaded.tags, loaded.summary, loaded.job_type) == (["a"], "s", "Full-time")


# --- priority sources -----------------------------------------------------------

def test_priority_sources_are_sent_first_and_win_when_a_job_is_on_two_boards(now, config):
    config["priority_sources"] = ["linkedin", "indeed"]
    state = State({"initialized": True})
    hour = timedelta(hours=1)
    jobs = [
        make_job(id="remoteok:1", company="A", posted_at=now),  # newest, but not a priority source
        make_job(id="indeed:1", company="B", posted_at=now - 3 * hour),
        make_job(id="linkedin:1", company="C", posted_at=now - 5 * hour),
        make_job(id="linkedin:2", company="D", posted_at=now - 2 * hour),
        make_job(id="indeed:9", company="E", posted_at=now - hour, source="Indeed via JSearch"),
        make_job(id="jsearch:7", company="C", posted_at=now - hour),  # same post as linkedin:1
    ]
    queue = build_queue(jobs, config, state, now)
    assert [j.id for j in queue] == ["linkedin:2", "linkedin:1", "indeed:9", "indeed:1", "remoteok:1"]
    assert state.is_known("jsearch:7")  # the LinkedIn copy was kept


def test_without_priority_sources_jobs_are_newest_first(now, config):
    state = State({"initialized": True})
    jobs = [make_job(id=f"{board}:1", company=board, posted_at=now - timedelta(hours=h))
            for board, h in (("linkedin", 3), ("remoteok", 1), ("indeed", 2))]
    assert [j.id for j in build_queue(jobs, config, state, now)] == ["remoteok:1", "indeed:1", "linkedin:1"]


def test_the_direct_source_is_fetched_before_jsearch():
    from jobbot.sources import SOURCES

    names = list(SOURCES)
    assert names.index("linkedin") < names.index("jsearch") and names.index("indeed") < names.index("jsearch")
