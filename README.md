# job-posting-alert

A Telegram bot that checks job boards every hour on GitHub Actions and sends new
posts to everyone who has subscribed to it. It only sends jobs that were posted
in the last 24 hours, match the job titles, and can be done from the Philippines.

The bot is not tied to one Telegram account. Anyone who sends it `/start`
becomes a subscriber. All subscribers get the same alerts and share one list of
job titles.

## How it works

Each run:

1. Reads the commands people sent the bot (`/start`, `/stop`, `/add`, `/remove`, `/list`),
   updates subscribers and `config.yml`, and replies.
2. Fetches each enabled source (Remote OK, We Work Remotely, JSearch, Himalayas, Jobicy, Indeed, LinkedIn).
3. Keeps a job only if **all** of these are true:
   - it was posted within the last 24 hours;
   - its title contains one of the `job_titles` and none of the `exclude` words;
   - it is located in the Philippines, **or** it is remote and its region mentions
     Philippines, Asia, APAC, worldwide or anywhere. Jobs restricted to other
     regions (for example "USA Only") are dropped.
4. Sends one Telegram message per job to every subscriber, at most 20 jobs per run.
   A message shows the title, company, pay, region, when it was posted, the source
   and the link, plus these when the job board gives them: job type (full-time,
   contract, ...), work setup (remote or hybrid), experience level, up to 5 tags,
   and the first two lines or so of the description.
   Extra matches are held back, announced in a one-line summary, and sent on the next run.
5. Saves sent job IDs to `seen.json` so nothing is sent twice. It also saves each
   sent job's title and company: a job with the same title from the same company is
   skipped, which filters reposts and one post listed on two job boards. Entries
   older than 7 days are dropped, so a job that keeps being reposted comes back at
   most once a week. The workflow commits `seen.json` and `config.yml` back to the repo.

While nobody is subscribed, the bot does nothing. On the first run with a
subscriber only the 10 newest matches are sent; the rest are marked as seen.

**First batch.** A new subscriber is sent up to 10 of the most recent matching
jobs straight away, so they are not left waiting for the next new post. This
batch can include jobs older than 24 hours (up to 14 days); each message shows
how long ago the job was posted. After that they get the regular alerts.

If a source fails, the error is logged and the other sources still run. If a
source fails 3 runs in a row, subscribers get a Telegram warning.

## Setup

1. **Create a bot.** In Telegram, talk to [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the token.
2. **Add the secrets.** In the GitHub repo: Settings → Secrets and variables → Actions → New repository secret.

   | Secret | Value |
   | --- | --- |
   | `TELEGRAM_BOT_TOKEN` | the token from BotFather |
   | `OPENWEBNINJA_API_KEY` | your OpenWeb Ninja API key, used by the `jsearch`, `indeed` and `linkedin` sources. A secret with the older name `JSEARCH_API_KEY` still works, so you do not have to rename it. |
   | `TELEGRAM_INVITE_CODE` | optional; see "Who can use the bot" |

3. **Check workflow permissions.** The workflow asks for `contents: write` so it can commit
   `seen.json` and `config.yml`. If the push is rejected, set Settings → Actions → General →
   Workflow permissions to "Read and write permissions".
4. **Run it.** The workflow runs every hour by itself. To run it now: Actions → Job alert → Run workflow.
5. **Subscribe.** Open the bot in Telegram and send `/start`. The reply comes on the next run.

Never put the token or API key in a file that is committed. The code reads them
only from environment variables and never prints them.

## Who can use the bot

Anyone who can find the bot's username can send `/start`, get the alerts and
change the shared job titles. To limit it to people you choose, add a
`TELEGRAM_INVITE_CODE` secret. Then only `/start <code>` subscribes, and people
without the code cannot use the other commands.

Subscribers are stored in `seen.json` as Telegram chat IDs (numbers only, no
names). If the repository is public, those numbers are visible to anyone; make
the repository private if that matters to you.

The bot answers only when the workflow runs, so every command is answered up to
an hour later. To have commands answered at once, see "Instant command replies".

## Sources

| Source | What it covers | Key needed |
| --- | --- | --- |
| Remote OK | remote jobs worldwide | no |
| We Work Remotely | remote jobs worldwide | no |
| JSearch | jobs located in the Philippines, from Google for Jobs (includes LinkedIn, Indeed, JobStreet posts) | OpenWeb Ninja key |
| Himalayas | remote jobs open to the Philippines, searched by job title; fetched every 3 hours | no |
| Jobicy | the 100 newest remote jobs worldwide; fetched every 2 hours | no |
| Indeed | jobs on Indeed Philippines, searched by job title | OpenWeb Ninja key |
| LinkedIn | LinkedIn jobs in the Philippines, searched by job title | OpenWeb Ninja key |

Each source's terms were checked before it was added. Remote OK, Himalayas and
Jobicy ask for a visible credit and a link back to their page, which every
message has. Not included: OnlineJobs.ph (terms forbid automated access without
permission), JobStreet (forbids and blocks bots), and Remotive
(its free API delays jobs by 24 hours, so nothing would pass the 24-hour rule).

The bot does not visit LinkedIn or Indeed itself. Those two sources come from
OpenWeb Ninja's Real-Time LinkedIn Data and Real-Time Indeed Data APIs, which
you subscribe to in the same developer portal as JSearch.

**JSearch quota.** The key comes from the OpenWeb Ninja developer portal
(<https://app.openwebninja.com>); a RapidAPI key will not work. The free plan
allows 200 requests a month and the bot uses one request per job title per fetch, so it
does not call JSearch every hour. It spaces fetches out to fit `monthly_requests` in
`config.yml`:

| Job titles | JSearch is fetched every |
| --- | --- |
| 1 | 5 hours |
| 2 | 9 hours |
| 3 | 13 hours |
| 5 | 21 hours |

So a JSearch job can reach you several hours after it was posted, and adding titles
slows it down further. Each fetch returns at most 10 jobs per title. Results that
name another country are dropped; results with no location follow `allow_unstated_region`. A local run
(including `--dry-run`) also uses requests when a fetch is due.

**No limit.** `monthly_requests: 0` switches the spacing off: the source is
searched on every hourly check and every `/scan`. This is the current setting for
JSearch, Indeed and LinkedIn. With 3 job titles it uses about 2,200 requests a
month per API, so it needs plans that cover that. If a quota runs out, that
source fails until it resets and subscribers get a warning after 3 failed runs;
set a number again to bring the spacing back.

**Indeed and LinkedIn quota.** Both use the same key as JSearch and the same
rule: one request per job title per fetch (10 jobs each), spaced out to fit the
`monthly_requests` set under `indeed:` and `linkedin:` in `config.yml`. Each API
has its own quota, so set each number to what your plan shows in the portal. With
`monthly_requests: 100` and 2 job titles, each is fetched every 17 hours.

A post that is on Indeed or LinkedIn and also turns up in JSearch is sent once.
LinkedIn gives a posting date and a label such as "17 hours ago" instead of an
exact time, so the time shown for LinkedIn jobs is correct to the hour at best.

## Editing job titles

**From Telegram** (answered on the next hourly run, or at once with the Worker below):

| Command | What it does |
| --- | --- |
| `/start` | subscribe to alerts (`/start <code>` if an invite code is set) |
| `/stop` | unsubscribe |
| `/add <title>` | add a job title, e.g. `/add data entry` |
| `/remove <title>` | remove a job title |
| `/list` | show current titles and excluded words |
| `/scan` | check for new jobs now instead of waiting for the next hourly check (needs the Worker with a GitHub token; one scan every 2 minutes). Sources that have a `monthly_requests` limit are still only searched when due. |

The title list is shared: a change by one subscriber applies to everyone.

**By editing `config.yml`** (on GitHub or locally):

```yaml
job_titles:        # title must contain one of these (case does not matter)
  - virtual assistant
  - customer support
exclude:           # title must contain none of these whole words
  - senior
sources:           # switch each source on or off
  remoteok: true
  weworkremotely: true
  jsearch: true
  himalayas: true
  jobicy: true
  indeed: true
  linkedin: true
jsearch:
  country: ph             # where JSearch looks for jobs
  monthly_requests: 200   # your JSearch plan's monthly quota
indeed:
  country: ph             # which Indeed site to search
  monthly_requests: 100   # your Indeed plan's monthly quota
linkedin:
  location: Philippines   # where LinkedIn looks for jobs
  monthly_requests: 100   # your LinkedIn plan's monthly quota
priority_sources:           # send jobs from these first
  - linkedin
  - indeed
notify_when_no_jobs: true   # say so when a check finds nothing
allow_unstated_region: true
```

`priority_sources`: jobs from these sources are sent first, in the order
listed, and the rest follow, newest first within each group. It also decides
which copy is kept when one job is on two boards, and which jobs make it into a
run when there are more than 20. A LinkedIn or Indeed post that arrived through
JSearch counts as LinkedIn or Indeed.

`notify_when_no_jobs`: with `true`, an automatic check that finds nothing new
sends "Checked at 10:07 AM (Philippine time): no new jobs." so you can see the
bot ran. The message arrives without a sound and goes to every subscriber, about
once an hour. A `/scan` is not affected: it always reports to the person who asked.

`allow_unstated_region`: many Remote OK posts do not say which regions they
accept. With `true` they are sent and marked "Region: not stated" (some will turn
out to be US-only). With `false` they are dropped.

## Instant command replies

Optional. By default commands wait for the next hourly run. With the small
Cloudflare Worker in `worker/`, Telegram hands each command to the Worker the
moment it is sent and the reply comes back in about a second. Job alerts stay
on the hourly GitHub schedule.

How it fits together:

- The Worker keeps the subscribers and the job titles (in a Cloudflare D1 database)
  and answers `/start`, `/stop`, `/add`, `/remove` and `/list`.
- The hourly run asks the Worker for the subscribers and titles, sends the jobs,
  and tells the Worker who has had their first batch and who blocked the bot.
  It copies the titles into `config.yml` so the repo shows the current list.
- With the Worker on, change job titles from Telegram. A title edited by hand in
  `config.yml` is overwritten on the next run. `exclude` and everything else in
  `config.yml` is still edited there.

Cloudflare's free plan is enough and needs no card. Setup, once:

```bash
cd worker
npm install
npx wrangler login                      # opens the browser; create a free account if needed
npx wrangler deploy                     # creates the database, prints the Worker's URL
openssl rand -hex 24                    # make up a secret; copy it
npx wrangler secret put WORKER_SECRET   # paste the secret
```

Then give the URL and the secret to the bot, under the names `WORKER_URL`
(for example `https://jobbot-commands.yourname.workers.dev`) and `WORKER_SECRET`:

1. as two more GitHub repository secrets, and
2. in your local `.env`.

Push the code, then connect Telegram to the Worker:

```bash
cd ..
python -m jobbot --connect-worker
```

This copies the current job titles and subscribers to the Worker and tells
Telegram to send messages there. Commands that were waiting are answered
straight away. Do the GitHub secrets first: once Telegram is connected to the
Worker, a run without them cannot see the subscribers.

**Hourly timer.** GitHub's own schedule often skips runs on a quiet repository,
so the Worker starts the job check itself, every hour at minute 7 (`[triggers]`
in `worker/wrangler.toml`). The same connection lets `/start` begin a job check
right away, so a new subscriber gets their first jobs in a minute or two. The
schedule in `.github/workflows/job-alert.yml` is kept only as a backup, every 6 hours.

This needs a GitHub token in the Worker: a fine-grained personal access token
for this repository only, with the repository permission "Actions: Read and
write" (<https://github.com/settings/personal-access-tokens>). Store it with
`npx wrangler secret put GITHUB_TOKEN`. The repository name is `GITHUB_REPO`
under `[vars]` in `worker/wrangler.toml`. If the token expires, the hourly runs
stop and only the 6-hour backup is left; the failed attempts show in the
Worker's log in the Cloudflare dashboard.

If you use an invite code, give the Worker the same one:
`npx wrangler secret put TELEGRAM_INVITE_CODE`.

To go back to hourly commands: `python -m jobbot --disconnect-worker`, then
remove `WORKER_URL` and `WORKER_SECRET` from the GitHub secrets and `.env`.
`--serve` cannot be used together with the Worker.

Worker tests (local database, no account needed): `cd worker && npm test`.

## Running locally

Needs Python 3.12 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m jobbot --dry-run     # print matches; sends nothing, saves nothing
python -m pytest               # tests use saved sample responses, no network
```

To keep the bot running on your own computer, so commands are answered within
seconds instead of on the next hourly run:

```bash
python -m jobbot --serve        # Ctrl+C to stop
```

Use either this or the GitHub Actions schedule, not both at once: two copies
would take each other's Telegram messages and send jobs twice.

A real local run needs the secrets. Copy `.env.example` to `.env` and fill it in;
`.env` is gitignored and is read automatically (real environment variables win):

```bash
cp .env.example .env    # then edit .env
python -m jobbot
```

## Adding a source

Every source is one module in `jobbot/sources/` that returns a list of `Job`
objects (`jobbot/models.py`): `id`, `title`, `company`, `location`, `pay`,
`posted_at` (UTC), `url`, `source`. Optional extras for the message: `job_type`,
`work_setup`, `level`, `tags`, `summary`; `jobbot/text.py` has helpers that clean
them up (`job_type_label`, `top_tags`, `summarize`).

1. Create `jobbot/sources/mysource.py`:

   ```python
   from ..models import Job

   NAME = "My Source"                      # shown in messages

   def parse(raw: str) -> list[Job]:       # pure: text in, jobs out
       ...

   def fetch(config) -> list[Job]:         # does the request, calls parse
       from . import http_get
       return parse(http_get("https://example.com/jobs.json"))
   ```

   - Make `id` unique across sources, e.g. `f"mysource:{native_id}"`.
   - `posted_at` must be timezone-aware UTC.
   - Set `remote=False` for on-site jobs; they are kept only if `location` is in the Philippines.
   - Set `always_allowed=True` if the source only lists jobs for people in the Philippines.
   - `fetch` receives the config, so a keyword-search source can read `config["job_titles"]`
     (see `jsearch.py`).
   - For an API with a request quota, add `min_interval_hours(config)` so it is not fetched every run.
2. Register it in `SOURCES` in `jobbot/sources/__init__.py`.
3. Add `mysource: true` under `sources:` in `config.yml`.
4. Save a small sample response in `tests/fixtures/` and add a parse test in `tests/test_sources.py`.

Check the site's robots.txt and terms of use before adding it. OnlineJobs.ph is
not included because its terms of use (clause 7.4) forbid automated access
without their permission.

## Files

```
jobbot/
  __main__.py          entry point and run order
  models.py            Job dataclass
  config.py            load/save config.yml
  matching.py          24-hour filter, title match, region rule
  state.py             seen.json
  telegram.py          messages and commands
  sources/             one module per source
tests/                 unit tests and saved sample responses
config.yml             job titles, exclude words, source switches
seen.json              subscribers, sent job IDs, held-back jobs, failure counts
.github/workflows/job-alert.yml
```
