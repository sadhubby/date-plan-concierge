# Put the Bot Online (Vercel + Upstash + GitHub Actions)

Status: Complete
Last Updated: 2026-12-14

## Overview

This guide puts the Telegram bot online so it answers people all the time,
without your computer running. Everything here is free and needs **no credit
card**. If any page asks for a payment method or offers an upgrade, skip it.

How the pieces fit:

- **Vercel** runs the bot. Telegram sends each message to
  `https://<project>.vercel.app/api/telegram`.
- **Upstash** (a free Redis database) holds the spot list, each chat's
  current search, and the message limits.
- **GitHub Actions** copies the Google Sheet into Upstash every 30 minutes.

The design is in [docs/features/hosting.md](../features/hosting.md).

## 1. Already done

- The bot has its own Google account.
- That account owns the Gemini API key, which is already in your local `.env`.
- The `sheet-reader` service account exists under the bot's account, and
  its JSON key file is saved **outside** this repository (for example
  `~/.config/date-plan-bot/sheet-reader.json`).
- The sheet is shared with the service account as **Viewer**.
- `python -m date_plan_concierge sync` works locally.

Treat the key file like a password: never commit it, paste it into chat, or
send it to anyone.

## 2. Upstash: create the database

1. Go to <https://console.upstash.com> and sign in with the **bot's** Google
   account.
2. Create a **Redis** database. Pick the **Free** plan and the region
   **US East (N. Virginia), `us-east-1`**. Leave "Eviction" off.

   Pick it to sit next to the bot, not next to you: Vercel runs the bot in
   Washington, D.C. (`iad1`) by default, and each message makes several
   Upstash calls. A database in Singapore would add seconds to every reply.
   If you ever change the function region in Vercel (**Settings →
   Functions**), keep the two together.
3. Open the database and find the **REST API** section. Copy:
   - `UPSTASH_REDIS_REST_URL` (starts with `https://`);
   - `UPSTASH_REDIS_REST_TOKEN` (the full-access token, not the read-only
     one).

Keep both somewhere safe for the next steps. No payment method is needed;
never upgrade the plan. If the free allowance ever runs out, the bot says it
can't read typed messages or that the spot list is unavailable. It never
charges you.

## 3. GitHub: add the secrets for the sync

In the repository on GitHub, open **Settings → Secrets and variables →
Actions → New repository secret** and add these four:

| Name | Value |
|---|---|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | The whole contents of the service-account JSON key file |
| `SPOTS_SPREADSHEET_ID` | The same ID as in your `.env` |
| `UPSTASH_REDIS_REST_URL` | From step 2 |
| `UPSTASH_REDIS_REST_TOKEN` | From step 2 |

For the JSON key, open the file in a text editor, select everything, copy,
and paste it as the secret's value. If you have the GitHub CLI (`gh`), this
does the same without the clipboard:

```sh
gh secret set GOOGLE_SERVICE_ACCOUNT_JSON < ~/.config/date-plan-bot/sheet-reader.json
```

GitHub keeps secrets encrypted and hides them in logs. The repository is
public, but secrets are not visible to anyone, and they are not given to
workflows run from other people's pull requests.

## 4. Run "Sync spots" once by hand

1. Open the **Actions** tab. If GitHub asks, enable workflows for this
   repository.
2. Pick **Sync spots** on the left, then **Run workflow**.
3. Wait for a green check. Open the run: the "Sync to Upstash" step should
   end with `Synced N listings to Upstash`.

From now on it runs every 30 minutes by itself.

## 5. Vercel: deploy the bot

1. Make a random webhook secret, on your computer:

   ```sh
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   It is a password Telegram sends with every update, so the bot can tell
   real updates from strangers.
2. Go to <https://vercel.com>, **Add New… → Project**, and import this
   repository. Stay on the **Hobby** (free) plan. Framework preset:
   **Other**. Leave the build settings empty.
3. Before you deploy, open **Environment Variables** and add:

   | Name | Value |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | Same as in your `.env` |
   | `TELEGRAM_WEBHOOK_SECRET` | The random secret from step 1 |
   | `GEMINI_API_KEY` | Same as in your `.env` (the bot account's key) |
   | `UPSTASH_REDIS_REST_URL` | From section 2 |
   | `UPSTASH_REDIS_REST_TOKEN` | From section 2 |

   Optional, same as locally: `GEMINI_MODEL`, `GEMINI_MAX_PER_MINUTE`,
   `GEMINI_MAX_PER_DAY`.
4. Click **Deploy** and wait for it to finish.
5. Note the **production domain**, shown under **Domains** on the project
   page, like `https://<project>.vercel.app`. Use that one, not the long
   per-deployment URL: those are protected by Vercel's login and would
   turn Telegram away.

If you change an environment variable later, it takes effect only after a
redeploy (**Deployments → ⋯ → Redeploy**).

Vercel's free Hobby plan is for **non-commercial** use only.

## 6. Point Telegram at Vercel

1. Add the same secret to your local `.env`:

   ```sh
   TELEGRAM_WEBHOOK_SECRET=the-secret-from-section-5
   ```

2. Stop the local bot if it is running (Ctrl+C), then run:

   ```sh
   python -m date_plan_concierge webhook set https://<project>.vercel.app/api/telegram
   python -m date_plan_concierge webhook info
   ```

   `webhook info` shows the URL, how many updates are waiting, and Telegram's
   last delivery error, if any.
3. Message the bot in Telegram: try `/start`, tap through a search, then
   type something like "cheap cafe in BGC".

## 7. Switching back to running locally

Telegram delivers to a webhook **or** to a running `bot` process, not both.

- To run locally:

  ```sh
  python -m date_plan_concierge webhook delete
  python -m date_plan_concierge bot
  ```

- To go back online, stop the local bot and run `webhook set` again with the
  same URL.

Locally, `bot` and `chat` still read the SQLite snapshot from
`python -m date_plan_concierge sync`. To push the sheet to Upstash by hand,
run `python -m date_plan_concierge sync --to upstash` with the two Upstash
settings in `.env`.

## 8. After updating the bot

- If an update adds a sheet column (like the optional `map_link`), run
  `python -m date_plan_concierge sync` once locally: until then `bot` and
  `chat` report the spot list unavailable, because the old local snapshot
  lacks the column. The online bot keeps working and picks the column up at
  the next "Sync spots" run (or run it by hand from the Actions tab).
- **Map links:** add a column named `map_link` to the `Spot` tab and paste
  a Google Maps share link (`https://…`) per spot. Spots without one just
  show no link.

## 9. When something is wrong

- **The bot doesn't answer:** run `python -m date_plan_concierge webhook info`
  and read the last error. "Wrong response from the webhook: 401" means the
  secret on Vercel and in `.env` differ; set them to the same value,
  redeploy, and run `webhook set` again. "500" means a setting is missing on
  Vercel. If no error is shown, the bot received the message but failed
  while handling it (for example a wrong `TELEGRAM_BOT_TOKEN` on Vercel):
  read Vercel's logs.
- **Vercel's logs:** the project page → **Logs** (or **Deployments → the
  latest one → Functions**). Messages say what failed without showing
  secrets or message text, for example `bot is not configured: …`.
- **"Spot list unavailable":** the sync hasn't run or failed, or Upstash
  can't be reached (check the Upstash URL and token on Vercel). Check the
  **Actions** tab; GitHub emails you when a scheduled run fails.
- **"I can't read typed messages right now":** Gemini is down, rejected
  the key, or its free quota is used up. Buttons keep working.
- **"I can't read more typed messages right now":** the bot's own
  per-minute, per-hour or per-day limit was reached. It clears by itself.

## 10. Limits and caveats

- **Upstash free tier:** about 500,000 commands a month. One typed message
  uses roughly 20, a button tap a few, and the sync about 1,500 a month.
  These numbers have changed before; check the database page in Upstash.
- **GitHub Actions:** free for public repositories. Scheduled runs can
  start late when GitHub is busy. GitHub **turns the schedule off after 60
  days without activity** in the repository; turn it back on from the
  Actions tab ("Enable workflow"). Until then the bot keeps the last list.
- **Vercel Hobby:** non-commercial use only; each request may run up to
  300 seconds, far more than the bot needs.
- **Gemini free tier:** each typed message makes up to two Gemini calls
  (reading it, then writing the reply line). The free tier has a small
  per-minute limit; past it, the line is skipped or typed messages point to
  `/find` for a minute. Google may use messages to improve its products and
  people may review them, so users shouldn't type anything personal. Users
  must be 18 or older, and serving the EEA, the UK or Switzerland needs the
  paid tier. See [docs/features/ai-chat.md](../features/ai-chat.md).
