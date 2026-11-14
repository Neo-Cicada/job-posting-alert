// Cloudflare Worker: answers the bot's Telegram commands the moment they arrive.
//
// Telegram calls POST /telegram for every message (a webhook). The reply goes
// back in the response to that call, so the Worker never needs the bot token.
// Subscribers and job titles live in the D1 database bound as DB.
//
// The hourly job on GitHub Actions (python -m jobbot) reads them with
// GET /state and reports back with POST /state. Both need WORKER_SECRET.
//
// The Worker also starts that job every hour (see [triggers] in wrangler.toml),
// because GitHub's own schedule often skips runs.
//
// Keep the command replies the same as jobbot/telegram.py (handle_command),
// which is still used when the bot runs without this Worker.

const USAGE =
  "Commands:\n" +
  "/add <title> - add a job title\n" +
  "/remove <title> - remove a job title\n" +
  "/list - show job titles\n" +
  "/scan - check for new jobs now\n" +
  "/stop - stop getting alerts";

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS subscribers (
     chat_id TEXT PRIMARY KEY,
     joined TEXT NOT NULL,
     welcomed INTEGER NOT NULL DEFAULT 0)`, // 0 = has not had the first batch of jobs yet
  `CREATE TABLE IF NOT EXISTS titles (
     id INTEGER PRIMARY KEY AUTOINCREMENT,
     title TEXT NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS settings (
     key TEXT PRIMARY KEY,
     value TEXT NOT NULL)`,
];

const SCAN_COOLDOWN_SECONDS = 120; // one manual scan at a time, for everyone together

const preparedDatabases = new WeakSet();

async function prepare(db) {
  if (preparedDatabases.has(db)) return;
  await db.batch(SCHEMA.map((sql) => db.prepare(sql)));
  preparedDatabases.add(db);
}

const esc = (text) =>
  String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const fold = (text) => text.trim().toLowerCase();

function sameSecret(given, expected) {
  if (!expected || typeof given !== "string" || given.length !== expected.length) return false;
  let diff = 0;
  for (let i = 0; i < expected.length; i++) diff |= given.charCodeAt(i) ^ expected.charCodeAt(i);
  return diff === 0;
}

// --- database ---------------------------------------------------------------

async function getTitles(db) {
  const { results } = await db.prepare("SELECT id, title FROM titles ORDER BY id").all();
  return results;
}

async function getSetting(db, key, fallback) {
  const row = await db.prepare("SELECT value FROM settings WHERE key = ?").bind(key).first();
  return row ? JSON.parse(row.value) : fallback;
}

function setSetting(db, key, value) {
  return db
    .prepare("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    .bind(key, JSON.stringify(value));
}

async function isSubscribed(db, chatId) {
  return Boolean(await db.prepare("SELECT 1 FROM subscribers WHERE chat_id = ?").bind(chatId).first());
}

async function titlesText(db) {
  const titles = await getTitles(db);
  if (!titles.length) return "No job titles yet. Add one with /add <title>";
  let reply = "Job titles:\n" + titles.map((t) => `• ${esc(t.title)}`).join("\n");
  const exclude = await getSetting(db, "exclude", []);
  if (exclude.length) reply += "\n\nExcluded words:\n" + exclude.map((w) => `• ${esc(w)}`).join("\n");
  return reply;
}

// --- commands ---------------------------------------------------------------

/** Apply one command. Returns { reply, subscribed }; reply is null if the text is not a command. */
export async function handleCommand(text, chatId, env) {
  const db = env.DB;
  text = (text || "").trim();
  if (!text.startsWith("/")) return { reply: null };
  const space = text.search(/\s/);
  const command = (space < 0 ? text : text.slice(0, space)).split("@")[0].toLowerCase(); // "/add@my_bot" -> "/add"
  const arg = space < 0 ? "" : text.slice(space).trim().split(/\s+/).join(" ");
  const subscribed = await isSubscribed(db, chatId);

  if (command === "/start") {
    if (subscribed) return { reply: "You are already subscribed.\n\n" + esc(USAGE) };
    const invite = (env.TELEGRAM_INVITE_CODE || "").trim();
    if (invite && arg !== invite) return { reply: "This bot needs an invite code. Send: /start <code>" };
    await db
      .prepare("INSERT OR IGNORE INTO subscribers (chat_id, joined) VALUES (?, ?)")
      .bind(chatId, new Date().toISOString())
      .run();
    const when = canStartRun(env) ? "in a minute or two" : "on the next hourly check";
    return {
      subscribed: true,
      reply:
        `You are subscribed. You will get a few recent jobs ${when}, then new ` +
        "matching jobs as they are posted (checked every hour).\n\n" +
        (await titlesText(db)) + "\n\n" + esc(USAGE),
    };
  }

  if (!subscribed) return { reply: "Send /start to subscribe to job alerts." };

  if (command === "/stop") {
    await db.prepare("DELETE FROM subscribers WHERE chat_id = ?").bind(chatId).run();
    return { reply: "You are unsubscribed. Send /start to subscribe again." };
  }

  if (command === "/list") return { reply: await titlesText(db) };

  if (command === "/scan") {
    if (!canStartRun(env)) return { reply: "Manual scans are not set up for this bot." };
    const last = await getSetting(db, "last_scan", 0);
    const wait = Math.ceil(SCAN_COOLDOWN_SECONDS - (Date.now() - last) / 1000);
    if (wait > 0) return { reply: `A scan was started a moment ago. Try again in ${wait} seconds.` };
    if (!(await startRun(env, chatId))) return { reply: "Could not start a scan. Please try again later." };
    await setSetting(db, "last_scan", Date.now()).run();
    return {
      reply:
        "Scanning now. New jobs arrive in a minute or two, and I will tell you if there are none.\n\n" +
        "Sources with a monthly quota (JSearch, Indeed, LinkedIn) are only searched when their next check is due.",
    };
  }

  if (command === "/add") {
    if (!arg) return { reply: "Usage: /add <title>" };
    const titles = await getTitles(db);
    if (titles.some((t) => fold(t.title) === fold(arg))) return { reply: `Already in the list: ${esc(arg)}` };
    await db.prepare("INSERT INTO titles (title) VALUES (?)").bind(arg).run();
    return { reply: `Added: ${esc(arg)}` };
  }

  if (command === "/remove") {
    if (!arg) return { reply: "Usage: /remove <title>" };
    const found = (await getTitles(db)).find((t) => fold(t.title) === fold(arg));
    if (!found) return { reply: `Not in the list: ${esc(arg)}` };
    await db.prepare("DELETE FROM titles WHERE id = ?").bind(found.id).run();
    return { reply: `Removed: ${esc(found.title)}` };
  }

  return { reply: esc(USAGE) };
}

// --- GitHub: start a job check ------------------------------------------------

function canStartRun(env) {
  return Boolean(env.GITHUB_TOKEN && env.GITHUB_REPO);
}

/** Start the "Job alert" workflow now. Used every hour, for /scan, and when
 *  someone subscribes so they get their first jobs without waiting for the next
 *  hourly run. Needs GITHUB_TOKEN and GITHUB_REPO. Returns true if GitHub
 *  accepted it. With notifyChat, the run tells that chat how the scan went. */
async function startRun(env, notifyChat = "") {
  const workflow = env.GITHUB_WORKFLOW || "job-alert.yml";
  const response = await fetch(
    `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "jobbot-commands-worker",
      },
      body: JSON.stringify({
        ref: env.GITHUB_BRANCH || "main",
        ...(notifyChat ? { inputs: { notify_chat: notifyChat } } : {}),
      }),
    },
  );
  if (!response.ok) console.error(`Could not start the workflow: HTTP ${response.status}`);
  return response.ok;
}

// --- HTTP -------------------------------------------------------------------

const json = (data, status = 200) => Response.json(data, { status });

async function telegramWebhook(request, env, ctx) {
  if (!sameSecret(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), env.WORKER_SECRET)) {
    return json({ error: "forbidden" }, 403);
  }
  let update;
  try {
    update = await request.json();
  } catch {
    return json({ ok: true });
  }
  const message = update.message || {};
  const chatId = message.chat && message.chat.id != null ? String(message.chat.id) : "";
  if (!chatId) return json({ ok: true });

  let result;
  try {
    result = await handleCommand(message.text, chatId, env);
  } catch (error) {
    // Answer 200 anyway: on an error status Telegram would send the same message again and again.
    console.error("Command failed:", error);
    result = { reply: "Something went wrong. Please try again in a moment." };
  }
  if (result.subscribed && canStartRun(env)) ctx.waitUntil(startRun(env));
  if (!result.reply) return json({ ok: true });
  // Telegram runs the method named in the webhook response: this sends the reply.
  return json({
    method: "sendMessage",
    chat_id: chatId,
    text: result.reply,
    parse_mode: "HTML",
    disable_web_page_preview: true,
  });
}

function authorized(request, env) {
  const header = request.headers.get("Authorization") || "";
  return sameSecret(header.replace(/^Bearer\s+/i, ""), env.WORKER_SECRET);
}

async function readState(env) {
  const db = env.DB;
  const { results } = await db.prepare("SELECT chat_id, joined, welcomed FROM subscribers ORDER BY joined").all();
  return json({
    subscribers: Object.fromEntries(results.map((r) => [r.chat_id, r.joined])),
    welcome_pending: results.filter((r) => !r.welcomed).map((r) => r.chat_id),
    job_titles: (await getTitles(db)).map((t) => t.title),
    seeded: await getSetting(db, "seeded", false),
  });
}

const strings = (value) => (Array.isArray(value) ? value.map(String) : []);

async function writeState(request, env) {
  const db = env.DB;
  const body = await request.json();
  const statements = [];
  for (const chatId of strings(body.welcomed)) {
    statements.push(db.prepare("UPDATE subscribers SET welcomed = 1 WHERE chat_id = ?").bind(chatId));
  }
  for (const chatId of strings(body.gone)) {
    statements.push(db.prepare("DELETE FROM subscribers WHERE chat_id = ?").bind(chatId));
  }
  if (Array.isArray(body.exclude)) statements.push(setSetting(db, "exclude", strings(body.exclude)));

  // The first time only: copy in the titles and subscribers the bot already had.
  const seed = body.seed;
  if (seed && !(await getSetting(db, "seeded", false))) {
    for (const title of strings(seed.job_titles)) {
      statements.push(db.prepare("INSERT INTO titles (title) VALUES (?)").bind(title));
    }
    for (const [chatId, joined] of Object.entries(seed.subscribers || {})) {
      statements.push(
        db
          .prepare("INSERT OR IGNORE INTO subscribers (chat_id, joined, welcomed) VALUES (?, ?, 1)")
          .bind(String(chatId), String(joined)),
      );
    }
    statements.push(setSetting(db, "seeded", true));
  }
  if (statements.length) await db.batch(statements);
  return json({ ok: true });
}

export default {
  // Runs on the timer set in wrangler.toml.
  async scheduled(controller, env, ctx) {
    if (!canStartRun(env)) {
      console.error("Hourly job check not started: GITHUB_TOKEN or GITHUB_REPO is not set");
      return;
    }
    // Throwing marks this run as failed in Cloudflare's log.
    if (!(await startRun(env))) throw new Error("GitHub did not start the job check");
  },

  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);
    if (!env.WORKER_SECRET) return json({ error: "WORKER_SECRET is not set" }, 500);

    if (pathname === "/telegram" && request.method === "POST") {
      await prepare(env.DB);
      return telegramWebhook(request, env, ctx);
    }
    if (pathname === "/state") {
      if (!authorized(request, env)) return json({ error: "forbidden" }, 403);
      await prepare(env.DB);
      if (request.method === "GET") return readState(env);
      if (request.method === "POST") return writeState(request, env);
    }
    return json({ error: "not found" }, 404);
  },
};
