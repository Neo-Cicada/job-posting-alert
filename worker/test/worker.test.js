// Runs the Worker against a local, throwaway D1 database. No network, no Cloudflare account.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { getPlatformProxy } from "wrangler";

import worker from "../src/index.js";

const SECRET = "test-secret";
let platform;
let env;
const waiting = [];
const ctx = { waitUntil: (promise) => waiting.push(promise) };

before(async () => {
  platform = await getPlatformProxy({ configPath: "wrangler.toml", persist: false });
  env = { DB: platform.env.DB, WORKER_SECRET: SECRET };
});
after(() => platform.dispose());

async function say(chatId, text, secret = SECRET, extraEnv = {}) {
  const request = new Request("https://bot.example/telegram", {
    method: "POST",
    headers: { "X-Telegram-Bot-Api-Secret-Token": secret },
    body: JSON.stringify({ update_id: 1, message: { chat: { id: chatId }, text } }),
  });
  const response = await worker.fetch(request, { ...env, ...extraEnv }, ctx);
  return { status: response.status, body: await response.json() };
}

async function state(method = "GET", body, secret = SECRET) {
  const request = new Request("https://bot.example/state", {
    method,
    headers: { Authorization: `Bearer ${secret}` },
    body: body ? JSON.stringify(body) : undefined,
  });
  const response = await worker.fetch(request, env, ctx);
  return { status: response.status, body: await response.json() };
}

test("requests without the secret are refused", async () => {
  assert.equal((await say(1, "/list", "wrong")).status, 403);
  assert.equal((await state("GET", undefined, "wrong")).status, 403);
  assert.equal((await state("POST", { gone: ["1"] }, "")).status, 403);
});

test("the bot's existing titles and subscribers are copied in once", async () => {
  const seed = { job_titles: ["virtual assistant", "customer support"], subscribers: { 50: "2026-11-01T00:00:00+00:00" } };
  await state("POST", { seed, exclude: ["senior"] });
  await state("POST", { seed: { job_titles: ["should be ignored"], subscribers: {} } });
  const { body } = await state();
  assert.deepEqual(body.job_titles, ["virtual assistant", "customer support"]);
  assert.deepEqual(body.subscribers, { 50: "2026-11-01T00:00:00+00:00" });
  assert.deepEqual(body.welcome_pending, []); // existing subscribers do not get a first batch again
  assert.equal(body.seeded, true);
});

test("commands need /start first, and the reply is sent through the webhook response", async () => {
  const before = await say(7, "/list");
  assert.equal(before.body.text, "Send /start to subscribe to job alerts.");
  assert.equal(before.body.method, "sendMessage");
  assert.equal(before.body.chat_id, "7");
  assert.equal(before.body.parse_mode, "HTML");

  const start = await say(7, "/start");
  assert.match(start.body.text, /^You are subscribed\. You will get a few recent jobs on the next hourly check/);
  assert.match(start.body.text, /• virtual assistant\n• customer support/);
  assert.match(start.body.text, /Excluded words:\n• senior/);
  assert.match((await say(7, "/start")).body.text, /^You are already subscribed/);

  const { body } = await state();
  assert.deepEqual(Object.keys(body.subscribers).sort(), ["50", "7"]);
  assert.deepEqual(body.welcome_pending, ["7"]);
});

test("/add, /remove and /list", async () => {
  assert.equal((await say(7, "/add")).body.text, "Usage: /add <title>");
  assert.equal((await say(7, "/add  Data   Entry ")).body.text, "Added: Data Entry");
  assert.equal((await say(7, "/add data entry")).body.text, "Already in the list: data entry");
  assert.equal((await say(7, "/add@my_bot <b>x</b>")).body.text, "Added: &lt;b&gt;x&lt;/b&gt;");
  assert.equal((await say(7, "/list")).body.text.split("\n\n")[0],
    "Job titles:\n• virtual assistant\n• customer support\n• Data Entry\n• &lt;b&gt;x&lt;/b&gt;");
  assert.equal((await say(7, "/remove <B>X</B>")).body.text, "Removed: &lt;b&gt;x&lt;/b&gt;");
  assert.equal((await say(7, "/remove DATA ENTRY")).body.text, "Removed: Data Entry");
  assert.equal((await say(7, "/remove nothing")).body.text, "Not in the list: nothing");
  assert.match((await say(7, "/whatever")).body.text, /^Commands:/);
  assert.deepEqual((await state()).body.job_titles, ["virtual assistant", "customer support"]);
});

test("plain text and updates without a chat get no reply", async () => {
  assert.deepEqual((await say(7, "hello")).body, { ok: true });
  const request = new Request("https://bot.example/telegram", {
    method: "POST",
    headers: { "X-Telegram-Bot-Api-Secret-Token": SECRET },
    body: JSON.stringify({ update_id: 2, edited_message: {} }),
  });
  assert.deepEqual(await (await worker.fetch(request, env, ctx)).json(), { ok: true });
});

test("the hourly job marks first batches as sent and removes people who blocked the bot", async () => {
  await state("POST", { welcomed: ["7"], gone: ["50"] });
  const { body } = await state();
  assert.deepEqual(Object.keys(body.subscribers), ["7"]);
  assert.deepEqual(body.welcome_pending, []);
});

test("/stop, then /start again gets a new first batch", async () => {
  assert.equal((await say(7, "/stop")).body.text, "You are unsubscribed. Send /start to subscribe again.");
  assert.deepEqual((await state()).body.subscribers, {});
  await say(7, "/start");
  assert.deepEqual((await state()).body.welcome_pending, ["7"]);
});

test("invite code", async () => {
  const invite = { TELEGRAM_INVITE_CODE: "letmein" };
  assert.equal((await say(8, "/start", SECRET, invite)).body.text, "This bot needs an invite code. Send: /start <code>");
  assert.equal((await say(8, "/start nope", SECRET, invite)).body.text, "This bot needs an invite code. Send: /start <code>");
  assert.match((await say(8, "/start letmein", SECRET, invite)).body.text, /^You are subscribed/);
});

test("a new subscriber starts a job check when GitHub is connected", async () => {
  const calls = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    calls.push({ url, options });
    return new Response(null, { status: 204 });
  };
  try {
    const github = { GITHUB_TOKEN: "t", GITHUB_REPO: "someone/some-repo" };
    const start = await say(9, "/start", SECRET, github);
    assert.match(start.body.text, /a few recent jobs in a minute or two/);
    await Promise.all(waiting);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "https://api.github.com/repos/someone/some-repo/actions/workflows/job-alert.yml/dispatches");
    assert.equal(calls[0].options.body, '{"ref":"main"}');
    await say(9, "/list", SECRET, github);
    assert.equal(calls.length, 1); // only /start does it
  } finally {
    globalThis.fetch = realFetch;
  }
});

test("the hourly timer starts a job check on GitHub", async () => {
  const calls = [];
  const realFetch = globalThis.fetch;
  let status = 204;
  globalThis.fetch = async (url) => {
    calls.push(url);
    return new Response(null, { status });
  };
  const realError = console.error;
  console.error = () => {};
  try {
    const github = { GITHUB_TOKEN: "t", GITHUB_REPO: "someone/some-repo" };
    await worker.scheduled({}, { ...env, ...github }, ctx);
    assert.deepEqual(calls, ["https://api.github.com/repos/someone/some-repo/actions/workflows/job-alert.yml/dispatches"]);
    status = 401; // an expired token must show up as a failed run
    await assert.rejects(worker.scheduled({}, { ...env, ...github }, ctx));
    await worker.scheduled({}, env, ctx); // no token: nothing is called
    assert.equal(calls.length, 2);
  } finally {
    globalThis.fetch = realFetch;
    console.error = realError;
  }
});

test("/scan starts a job check, tells the run who asked, and has a cooldown", async () => {
  const bodies = [];
  const realFetch = globalThis.fetch;
  let status = 204;
  globalThis.fetch = async (url, options) => {
    bodies.push(JSON.parse(options.body));
    return new Response(null, { status });
  };
  const realError = console.error;
  console.error = () => {};
  try {
    const github = { GITHUB_TOKEN: "t", GITHUB_REPO: "someone/some-repo" };
    assert.equal((await say(7, "/scan")).body.text, "Manual scans are not set up for this bot.");
    assert.equal((await say(123, "/scan", SECRET, github)).body.text, "Send /start to subscribe to job alerts.");

    status = 401;
    assert.equal((await say(7, "/scan", SECRET, github)).body.text, "Could not start a scan. Please try again later.");
    status = 204;
    assert.match((await say(7, "/scan", SECRET, github)).body.text, /^Scanning now\./);
    assert.deepEqual(bodies.at(-1), { ref: "main", inputs: { notify_chat: "7" } });

    const count = bodies.length;
    assert.match((await say(7, "/scan", SECRET, github)).body.text, /^A scan was started a moment ago\. Try again in \d+ seconds\.$/);
    assert.equal(bodies.length, count); // nothing started during the cooldown
  } finally {
    globalThis.fetch = realFetch;
    console.error = realError;
  }
});
