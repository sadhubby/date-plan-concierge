# Telegram Bot

Status: Complete
Last Updated: 2026-12-14

## Overview

Step 2 of the roadmap: a Telegram bot that lets anyone find date spots
from the shared Google Sheet by tapping buttons. It sits on top of the spot
query layer (`docs/features/spot-query.md`): every search the bot runs is
a `SpotQuery` passed to `search()`. Step 3 added AI (see `ai-chat.md`) that turns free-text
messages into a `SpotQuery`; typed messages plug into this bot.

## Intent

The owner wants other people, not only themselves, to be able to message
the bot and get spot suggestions. People who message it do not know the
sheet's categories, areas or spend bases, and until step 3 there is no
free-text understanding, so every request is made by tapping buttons that
cannot be filled in wrong.

## Goals, non-goals, anti-goals

- **Goal:** anyone who finds the bot can run a search to the end with
  buttons only, and get results with the reason each spot is listed.
- **Goal:** buttons for categories and areas come from the active spots in
  the snapshot, so adding a sheet row adds a button without a code change.
- **Goal:** the bot runs as one long-lived process
  (`python -m date_plan_concierge bot`) on any machine that stays online.
- **Non-goal:** free-text requests, AI, and tag filtering (step 3; superseded for typed messages by ai-chat.md).
- **Non-goal:** user accounts, saved searches, history between searches,
  group-chat behavior beyond what works by default.
- **Non-goal:** choosing a host, running the bot as a service, or
  scheduled sync (a later step; see Open items).
- **Non-goal:** writing to the Google Sheet.
- **Anti-goal:** asserting anything the sheet does not record (as in the
  spot-query spec). An empty result says no spot *in the sheet* matches,
  never that none exists.
- **Anti-goal:** the bot crashing or going silent on an old, repeated or
  unexpected button tap.
- **Anti-goal:** the bot token or user data leaking: the token never enters
  the repository or logs, and the bot stores nothing about who messaged it (superseded for typed messages by ai-chat.md).

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| A. Tap through buttons | Nobody can type it wrong; buttons track the sheet; most work to build | **Chosen by the owner** |
| B. Typed commands (`/find cafe bgc under 500`) | Quick to build; strangers must learn syntax, typos fail | Rejected |
| C. Browse only (`/spots` lists all) | Almost no work; no real search until step 3 | Rejected |

How it connects to Telegram (builder's-side calls, made by Claude):

| Approach | Trade-off | Decision |
|---|---|---|
| Long polling | No public URL or web server; works from any machine | **Chosen** |
| Webhook | Needs a public HTTPS endpoint; only pays off at scale | Rejected for now |

| Library | Trade-off | Decision |
|---|---|---|
| `python-telegram-bot` (v21+) | One dependency; handles polling, button callbacks, retries | **Chosen** |
| Standard library against the Bot API | No dependency; reimplements polling, retries, error handling | Rejected |

## The conversation

Decided with the owner: the button flow and the result content below.

```
/start (or /find)
Bot: Hi! I help you find date spots in Metro Manila. What are you looking for?
     [Cafe] [Food] [Gift Shop] [Activity] [Pop-ups] [Anything]
→ (Pop-ups only)  When?   [Today] [This weekend]
→ Where?                  [Makati] [BGC] [Manila] [Anywhere]
→ Budget?                 [No limit] [Per person] [Per item] [Per group]
→ (if a basis)            [Up to 300] [Up to 500] [Up to 1,000] [Up to 2,000]
Bot: <results>
     [New search]
```

- **Category step:** one button per distinct category among active spots,
  in first-seen sheet order, then `Anything`. `Pop-ups` appears only when
  a pop-up (`matching.is_popup`) runs today or this weekend, i.e. when
  `search()` with `popups_only=True` and `dates=(today, *next_weekend(today))`
  returns a match, so expired and undated pop-ups never lead to an empty
  When step. Choosing it sets `popups_only=True` and adds the When step.
  The sheet's own pop-up
  category (`Market/Pop-up`, matched with `normalize()`) gets no button of
  its own, since `Pop-ups` covers it. *(Claude's call.)*
- **Pop-ups in other searches** *(Claude's call)*: every non-Pop-ups
  search passes `dates=(today,)`. `search()` ignores dates for permanent
  spots, so they are unaffected; a pop-up appears under its category (or
  `Anything`) only when its recorded dates cover today. Expired and
  undated events never show outside the Pop-ups flow, and no change to
  `search.py` is needed.
- **When step:** `Today` = today in Asia/Manila; `This weekend` =
  `matching.next_weekend(today)`. Maps to `SpotQuery.dates`. Only options
  with a running pop-up are shown, in that order (`Today` if a pop-up
  covers today, `This weekend` if one covers the weekend); a tap on an
  option no longer shown restarts the flow.
- **Where step:** one button per distinct area among the spots the chosen
  category (and When, for pop-ups) would return, so no area leads to an
  empty list before the budget step, then `Anywhere`.
- **Budget step:** `No limit` first, so nobody has to think about a basis
  unless they want a budget. A basis button leads to the amount step.
  Amounts are inclusive ("up to"): `budget_inclusive=True`.
- `/help` explains the bot in two or three lines and offers `/find`.
- Any text message that is not a command gets a short reply pointing to
  `/find` (no free-text understanding yet; superseded for typed messages by ai-chat.md).

## Results

- Order: `SearchResult.matches` (definite, then possible), then
  `needs_check`, as `search()` returns them.
- Messages are Telegram HTML (the application's default parse mode). Text
  from the sheet, the user or Gemini is escaped (`bot_text.escape_text`);
  fixed texts contain no `<`, `>` or `&`.
- Each spot shows, one item per line: the name in bold and ` · area`; the
  price (`matching.format_price`); the location detail in italic; the
  address when recorded; and an "Open in Maps" link when the sheet's
  optional `map_link` column holds an `http(s)` URL.
- Possible matches are labeled "Might fit" on the price line with the match
  note. Needs-check entries are labeled "Check price" with their note
  (e.g. "price not recorded").
- The `chat` CLI prints the same messages as plain text (`plain_text`).
- At most 10 spots per search, counted across both groups: matches fill
  the 10 first, then needs-check entries take any room left. If anything
  is cut, a final line says how many more fit and how many more need a
  price check, and suggests narrowing the search. This keeps one search
  to one message, well under Telegram's 4,096-character limit.
  *(Claude's call.)*
- Empty result: "No spot in the sheet matches that yet." plus
  `[New search]`.
- Every results message ends with `[New search]`.

## Technical specs

- **Entry point:** a `bot` subcommand in `cli.py`, with `--database`
  defaulting to `data/spots.sqlite3` like the other commands.
- **Token:** read from the `TELEGRAM_BOT_TOKEN` environment variable
  (created with Telegram's @BotFather). Missing token: exit with a clear
  error. Never logged or committed.
- **Data:** the bot reads the SQLite snapshot through
  `repository.load_spots` at the start of each step that needs spots, so
  running `sync` while the bot is up takes effect without a restart. A
  missing or unreadable snapshot gives the user a short "the spot list is
  unavailable right now" reply and is logged for the owner.
- **State:** the choices made so far travel in each button's callback
  data; the bot keeps no per-user state. Telegram limits callback data to
  64 bytes, so the encoding must be compact. A tap whose data no longer
  makes sense (old message, a category removed by a sync) restarts the
  flow at the category step instead of failing.
- **Structure:** the conversation logic (which buttons to show for a set
  of choices, how choices become a `SpotQuery`, how a `SearchResult`
  becomes message text) is pure and has no Telegram imports, so it is
  tested with `unittest` like the rest of the project. A thin adapter
  module wires it to `python-telegram-bot`.
- **Dependency:** add `python-telegram-bot` to `pyproject.toml`.
- **Docs:** README and `docs/guides/run-local-prototype.md` gain a
  "Run the Telegram bot" section; `docs/architecture/local-prototype.md`
  gains the new modules and flow.

## Implementation notes

- **Typed chats:** typed chats now keep a short in-memory search per chat
  (see `ai-chat.md`); `/start`, `/find` and `[New search]` clear it.
- **Token redaction and clean startup errors:** `configure_logging(token, *secrets)`
  sets up INFO logging, keeps `httpx` at WARNING, and installs a formatter
  on the root handlers that replaces the token and any extra secrets (the Gemini key) with `[redacted]` in the
  fully formatted text, tracebacks included (PTB's own `telegram.ext`
  error records quote the token when Telegram rejects it). `run()` turns
  `InvalidToken` into `RuntimeError("Telegram rejected TELEGRAM_BOT_TOKEN;
  check the token from @BotFather.")` and any other startup
  `TelegramError` into `RuntimeError("Could not start the Telegram bot:
  <error type>")`, both raised `from None` and without Telegram's message
  text, so `cli.main` prints `Error: …` and exits 2 with no traceback.
- **Pop-ups only when one is running:** the `Pop-ups` button and the When
  options are driven by `search()` for today and this weekend (see the
  Category and When step bullets). The decoder accepts exactly the
  options displayed.
- **Character budget:** besides the 10-spot cap, `format_results` stops
  adding spot blocks once the next block would take the text past 3,800
  characters. Every spot left out is counted in its group in the
  "…and N more that fit / M more that need a price check" line, so a
  results message stays under Telegram's 4,096-character limit even
  with long map links.
- **Edited messages ignored:** the `/start`, `/find` and `/help` command
  handlers use `filters.UpdateType.MESSAGE`, and the text fallback adds
  `& filters.UpdateType.MESSAGE`, because an edited message has no
  `update.message` to reply to.
- **No repeated price note:** when a needs-check note equals
  `format_price(spot)` (the unpriced case), it is not repeated as a
  suffix: "Check price: Den (BGC) — price not recorded".

## Left to the builder

Module and function names; the exact callback-data encoding; message
formatting (plain text or HTML with escaping); exact wording of help,
fallback and error messages; how the "more matched" line reads; logging
setup.

## Open items

- **Hosting:** for others to reach the bot, the process must run on a
  machine that stays online. Where (a home machine, a small VPS, a
  hosted platform) and how the snapshot is refreshed there (the current
  sync uses the owner's personal Google login) are decided in a later
  step.
