# Hosting the Telegram Bot

Status: Complete
Last Updated: 2026-12-14

## Overview

Step 4 of the roadmap. The bot answers people all the time, without the
owner's computer, without a credit card anywhere, and without the owner's
personal Google account. It runs on Vercel's free Hobby plan as a Telegram
webhook. The current search per chat, the rate-limit counters and the spot
list live in a free Upstash Redis database. A scheduled GitHub Actions job
copies the sheet into Upstash. Google access (the Gemini key and a service
account that reads the sheet) belongs to a Google account made for the bot.

## Intent

The owner wants the bot available to other people at all hours. Three hard
constraints:

- it costs nothing;
- **no credit card is entered anywhere**;
- it does not run on the owner's personal Google account.

The bot's behavior stays exactly as built in steps 1–3: buttons, typed chat,
replies, limits and wording.

## Goals, non-goals, anti-goals

- **Goal:** the bot replies within a few seconds at any hour, with no
  sleeping and no warm-up delay beyond a normal serverless cold start.
- **Goal:** the spot list refreshes from the sheet automatically, about
  every 30 minutes, with no personal login and no weekly re-login.
- **Goal:** the owner can still try things on their own computer. `chat`
  keeps working with no cloud setup.
- **Goal:** a step-by-step setup guide the owner can follow once.
- **Non-goal:** a paid plan, any provider that needs a card, other
  messaging apps, a web front end, monitoring or alerting beyond the
  platforms' own logs.
- **Anti-goal:** anyone other than Telegram can drive the bot. Requests
  without Telegram's secret token are refused.
- **Anti-goal:** secrets in the repository. The repo is **public**. Keys
  live only in Vercel and GitHub encrypted settings and in the owner's
  git-ignored `.env`.
- **Anti-goal:** storing what people say. As in step 3, only the current
  search per chat is kept, now in Upstash, with the same 30-minute expiry.
  No message text is stored or logged.
- **Anti-goal:** surprise charges. Every account used has no payment
  method. Running out of a free allowance fails safely: typed chat gets the
  existing "can't read typed messages" reply. It never upgrades to paid.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| Small rented server (~US$5/month) | Bot runs unchanged; costs money and needs a card | Rejected by the owner (cost, card) |
| Google Cloud Run | Fits Python well; billing account requires a card | Rejected (card) |
| Render free web service | Smallest change; sleeps after ~15 min idle, so the first reply can take up to a minute | Rejected (owner chose always-fast) |
| Cloudflare Workers | Excellent free limits; our Python libraries don't run there, so a JavaScript rewrite | Rejected (rewrite) |
| A computer at home | No change, no accounts; off whenever that machine or the internet is | Rejected (availability) |
| **Vercel Hobby + Upstash Redis + GitHub Actions** | No card, always responsive; a moderate rebuild of the outer layer (webhook, shared storage, sync target) | **Chosen by the owner** |

## Accounts and ownership

Decided with the owner:

- **Bot's Google account:** a Gmail account made for the bot. It owns:
  - the Gemini API key (already created, free tier, no billing);
  - a Google Cloud project, with no billing, that has the Sheets API
    enabled and a **service account**. The sheet is shared with the
    service account as Viewer;
  - the Upstash account (sign in with Google).

  The Gemini key and the service account are in **separate** projects:
  AI Studio's own project for the key, and a separate project for the
  sheet reader.
- **Owner's GitHub (public repo) and Vercel:** host and run the code.
  Vercel is already linked to the owner's GitHub and deploys on every push
  to `main`.
- **Telegram bot:** stays registered to the owner. Nothing changes.

## How it works

```
Telegram ──webhook (secret token)──▶ Vercel function ──▶ same handlers as today
                                         │                    │
                                         │            Gemini (bot's key)
                                         ▼
                                   Upstash Redis ◀── GitHub Actions (every 30 min):
                                   chat state, limits,    read sheet with service
                                   spot list              account, write spot list
```

### Webhook (Vercel)

- One Python function receives Telegram updates by HTTPS POST. It does the
  following, in order:
  1. Checks Telegram's `X-Telegram-Bot-Api-Secret-Token` header against a
     setting. On a mismatch it returns 401 and does nothing else.
  2. Runs the existing handlers (`/start`, `/find`, `/help`, button taps,
     typed text).
  3. Returns 200 once the reply is sent.
- The free plan allows functions up to 300 s, so the 15 s Gemini timeout
  fits.
- Behavior and wording are identical to the long-polling bot. Button
  callback data, the search, the replies and the typed-chat logic are
  reused unchanged.
- If the function fails, it still returns quickly and logs without message
  text. This stops Telegram from retrying the same update over and over.
- *(Claude's call)* Each request is handled from start to finish inside
  that one request; nothing runs in the background after the response.
- *(Claude's call)* Keep `python-telegram-bot` and the existing
  `BotHandlers`.
  - The function builds a fresh `Application` (and its Upstash connection
    pool) for each request and feeds the update through `process_update`,
    so the handlers stay unchanged and nothing is tied to an earlier
    request's event loop. *(Changed in the plan from "once per cold
    start".)* Cost: one extra `getMe` call to Telegram per update.
  - Bundle size fits Vercel's 500 MB Python limit. Cold-start and reply
    times are measured on the first real deploy (not yet recorded).

### Shared storage (Upstash Redis)

- **Chat state:** the same `ChatState` per chat, stored with a 30-minute
  expiry (refreshed on each typed message that reaches Gemini, as today).
- **Rate limits:** the same numbers: 40 Gemini calls per chat per hour
  (raised from 20 by `conversational-replies.md`), 10 per minute
  and 200 per day for the whole bot, with the day in Asia/Manila time.
  - *(Claude's call)* Use fixed windows (hour, minute, day buckets with
    atomic increments and expiry) instead of today's sliding windows.
    - The buckets follow clock time. The day bucket is the Asia/Manila
      date, which the webhook gets from the same `_today_in_manila` the CLI
      uses.
    - A chat can send up to 40 messages in the minutes around an hour
      boundary. Accepted.
  - Attempts are still counted only when allowed, and failed Gemini calls
    still count.
- **Spot list:** one key holding the whole snapshot (10 spots today) as
  JSON, plus the time it was synced.
  - Each sync replaces the key with a single atomic write. There are no
    per-spot keys and no expiry.
  - The bot reads it once per update. If it's missing, the bot shows the
    existing `UNAVAILABLE_TEXT`.
  - *(Claude's call)* There's no age check and no "stale" note, matching
    the bot's behavior today. A failed sync keeps the last good list, the
    failed run shows in GitHub, and the sync time is kept for the owner to
    inspect.
- **When Upstash itself fails** *(Claude's call)*:
  - If the spot list can't be read, the bot shows `UNAVAILABLE_TEXT`, for
    buttons and typed chat alike.
  - If the rate limiter can't be reached, it **fails closed**: typed chat
    gets `AI_DOWN_TEXT` and Gemini isn't called.
  - If the chat state can't be read, it replies `AI_DOWN_TEXT` without
    calling Gemini.
  - If the chat state can't be saved after a reply, the reply still goes
    out and the failure is logged without message text.
- The Upstash free tier is 500,000 commands a month. At roughly 20 commands
  per typed message (two Gemini calls, each checked against the limits),
  that's about 25,000 messages a month.
  - *(Claude's call)* No extra budgeting beyond keeping commands per update
    small.
  - If the allowance runs out, the bot fails safely: it replies "can't read
    typed messages" or "spot list unavailable". It never upgrades to a paid
    plan.
- **Known trade-off** *(Claude's call)*: separate serverless copies can
  handle two messages from the same chat at once, so a follow-up typed
  within a second or two of another may overwrite it. Accepted. The
  in-process per-chat lock from step 3 stays for local runs.

### Sheet refresh (GitHub Actions)

- A scheduled workflow runs every 30 minutes *(Claude's call)* and can
  also be started by hand. It does the following:
  1. Installs the package.
  2. Runs `sync` with the service account and writes the spot list to
     Upstash.
- Secrets live in GitHub encrypted secrets: the service-account JSON,
  `SPOTS_SPREADSHEET_ID` and the Upstash URL and token. The workflow never
  prints them.
- A failed sync leaves the previous spot list in place. The run shows as
  failed in GitHub (GitHub emails the repo owner about failed scheduled
  runs by default).

### Local use

- `chat` works as today: in memory, reading the local SQLite snapshot.
- `sync` keeps writing the local SQLite snapshot by default. It writes to
  Upstash when told to (the exact switch is the builder's choice).
- `bot` (long polling) still works locally, but Telegram delivers to
  either a webhook or polling, not both. A CLI command:
  - sets the webhook (URL plus secret token);
  - deletes it, so the owner can switch back to local polling;
  - shows the current webhook status.

## Settings

| Setting | Where | Notes |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Vercel, local `.env` | existing |
| `TELEGRAM_WEBHOOK_SECRET` | Vercel, local `.env` (for the set-webhook command) | random string, letters, digits, `_` and `-` |
| `GEMINI_API_KEY`, optional `GEMINI_MODEL`, `GEMINI_MAX_PER_MINUTE`, `GEMINI_MAX_PER_DAY` | Vercel, local `.env` | existing; the key is now the bot account's |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | Vercel, GitHub secrets | Upstash's standard names |
| `SPOTS_SPREADSHEET_ID` | GitHub secrets, local `.env` | existing |
| `GOOGLE_SERVICE_ACCOUNT_JSON` (the key file's contents) | GitHub secrets | the workflow writes it to a temp file and points `GOOGLE_APPLICATION_CREDENTIALS` at it |

Secrets are never logged. The existing redacting log formatter covers the
token, the Gemini key and the Upstash token.

## Setup guide (owner, once)

Written as [docs/guides/deploy-vercel-upstash.md](../guides/deploy-vercel-upstash.md). It covers:

1. The service account and sharing the sheet (bot's Google account).
2. Upstash: sign in with the bot's Google account, create a free Redis
   database, copy the REST URL and token.
3. GitHub: add the repository secrets.
4. Vercel: import the repo (already linked) and add the environment
   variables.
5. Run the sync workflow once by hand and check it succeeded.
6. Point Telegram at the Vercel URL with the set-webhook command, then
   message the bot.
7. How to switch back to local polling, and where to read logs.

Each step says plainly that no payment method is needed and that nothing
should be upgraded.

## Technical specs

- **New runtime dependency:** an Upstash Redis client for Python, or plain
  HTTPS to Upstash's REST API through an already-installed HTTP library.
  Builder's choice: prefer no new dependency if it's simple.
- **Vercel Python function layout,** request handling and dependency
  installation are confirmed against Vercel's current docs at build time.
  So are the free-plan limits: 300 s maximum duration, non-commercial use.
- **The pure modules don't change in behavior:** `chat_logic`, `search`,
  `bot_text`, `bot_flow`. Storage sits behind small interfaces:
  - chat memory (`get`, `put`, `clear`);
  - rate limits (`try_acquire`);
  - spot source (load spots plus sync time).

  The current in-memory versions and SQLite reader stay for local use and
  tests, and the Upstash versions are added beside them.
- **Tests** use fakes for Telegram, Gemini and Upstash, and never call the
  network. The webhook secret check, the 401 path, storage expiry and limit
  windows are tested.

## Left to the builder

Module and file names; the Vercel entry-point shape; the Upstash key names
and value encoding; the exact CLI switches for sync target and webhook
commands; the workflow file details; the guide's wording.

## Open items

- Vercel's free-plan cron frequency is documented inconsistently. It isn't
  needed, because GitHub Actions does the refresh.
- GitHub may delay scheduled workflows when it's busy, and disables them
  after 60 days without repository activity. The guide mentions both.
- Upstash's free-tier numbers have changed before. Check them at setup.
