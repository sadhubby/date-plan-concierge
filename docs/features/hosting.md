# Hosting the Telegram Bot

Status: Draft (decision deferred)
Last Updated: 2026-12-13

## Overview

Today the bot (`python -m date_plan_concierge bot`) runs only while the
owner's terminal runs it, and `sync` uses the owner's personal Google login,
which expires about weekly (the OAuth app is in Testing mode). The goal is a
bot that is always on, for the owner and for others, without depending on
the owner's computer or personal Google login, with the spot list refreshed
automatically. The owner chose to defer this decision.

## What is already true

- The bot uses long polling: it only makes outgoing connections to Telegram
  and needs no public URL, so any always-on machine with internet works,
  including one behind a home router.
- Sync finds Google credentials through Application Default Credentials, so
  a **service account** works without code changes: create one in a Google
  Cloud project, share the sheet with its email as **Viewer**, put its key
  file on the host and point `GOOGLE_APPLICATION_CREDENTIALS` at it. This
  also ends the weekly login expiry. The service account belongs to a Google
  Cloud project the owner controls, but it never uses the owner's login and
  can only see sheets shared with it.
- Settings (`SPOTS_SPREADSHEET_ID`, `TELEGRAM_BOT_TOKEN`) can live in a
  git-ignored `.env` on the host, which the CLI loads automatically.

## Still to build

- **Automatic sync:** today `sync` is run by hand. Options: a scheduled job
  on the host (cron or a systemd timer, e.g. hourly), or a periodic job
  inside the bot process.
- **Run as a service:** start on boot and restart on failure (e.g. a systemd
  service).

## Options for where it runs

| Option | Trade-off |
|---|---|
| A. An always-on computer at home, as a background service | Free; goes down with power or internet cuts, or if the machine sleeps |
| B. A small cloud server, about US$4–6/month (e.g. Hetzner, DigitalOcean) | Most reliable and simplest to manage; small monthly cost. **Claude's pick** |
| C. A free cloud tier (Oracle Cloud Always Free, Google Cloud free micro VM) | No cost; signup still asks for a card, and free limits have quirks |

## Decision

Not made. Revisit when the owner wants the bot available to others
continuously.
