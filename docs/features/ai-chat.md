# AI Chat (typed requests)

Status: Complete
Last Updated: 2026-12-14

> **Updated by** [conversational-replies.md](conversational-replies.md):
> Gemini now writes a short line above typed replies, answers questions
> about the results shown (`question` intent), and typed searches take a
> price range. Where this page and that one differ, that one wins.

## Overview

Step 3 of the roadmap. People can type to the Telegram bot in plain words
("cheap cafe in BGC") and keep refining in a back-and-forth ("what about
Makati instead", "anything with vinyl?"). Gemini (free tier) reads each
message and says how the search should change; the bot's own code runs the
same `SpotQuery` / `search()` / `format_results()` path the buttons use and
writes the reply. The button flow (`/find`) is unchanged.

## Intent

The owner wants the bot to feel like a conversation, not only a button
menu, for themselves and for other people who message it. The search rules,
the sheet as the only source of truth, and the result format stay exactly as
built in steps 1 and 2.

## Goals, non-goals, anti-goals

- **Goal:** a typed message produces a search, a short clarifying question,
  or a pointer to `/find`; a follow-up message adjusts the previous search
  instead of starting over.
- **Goal:** typed searches cover everything `SpotQuery` supports: category,
  area, landmark ("near Rockwell"), budget with basis, under/up to, tags,
  pop-ups and dates.
- **Goal:** the bot keeps working when Gemini is unavailable (no key, rate
  limit, outage): typed messages then get a pointer to `/find`.
- **Non-goal:** free chat about anything else, recommendations beyond the
  sheet, distance or "near me", opening hours, reviews.
- **Non-goal:** a paid tier, other AI providers, hosting (see
  `docs/features/hosting.md`).
- **Non-goal:** group-chat behavior beyond what works by default.
- **Anti-goal:** the bot asserting anything the sheet does not record. The
  model writes only one short line (1–3 sentences) above a reply, from the
  sheet facts of the spots shown (see `conversational-replies.md`); every
  other bot sentence comes from fixed templates in code, and results come
  from `format_results()`. A
  request for something the sheet does not record ("chill", "romantic")
  matches only spots tagged that way, and otherwise the bot says it can't
  tell from the sheet.
- **Anti-goal:** storing what people say. Only the current search per chat
  is kept, in memory, for a limited time (see Conversation memory). Message
  text is never logged or written to disk.
- **Anti-goal:** strangers exhausting the free quota and breaking the bot
  for everyone (see Limits).

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| A. Extract and merge: the model returns structured changes to the current search; code merges them, searches and writes the reply from templates | Model can't put words in the bot's mouth; small prompts; easy to test with a fake model | **Chosen (Claude's call)** |
| B. Model sees the transcript and writes replies itself | Most natural replies; can invent facts the sheet doesn't record, more tokens, harder to test | Rejected: conflicts with the anti-goal |
| C. Tool-calling agent loop | Flexible; several model calls per message, overkill for one structured search | Rejected |

| Provider | Trade-off | Decision |
|---|---|---|
| Gemini free tier | Free; Google may use and human-review messages; EEA/UK/Swiss users require the paid tier; users must be 18+ | **Chosen by the owner** |
| Claude Haiku 5.5 (paid) | ~2–3 US cents per 100 messages; messages not used for training | Rejected by the owner |

## The conversation

Decided with the owner: back-and-forth, buttons stay, help text discloses
Google's data use.

```
You: cheap cafe in BGC
Bot: Under how much, and is that per person, per item or per group?
You: 300 per person
Bot: <results for Cafe, BGC, up to PHP 300 per person>
You: what about Makati instead
Bot: <results for Cafe, Makati, up to PHP 300 per person>
You: anything with vinyl?
Bot: <results for Cafe, Makati, ≤300 per person, tagged vinyl>
You: start over
Bot: Okay, starting fresh. What are you looking for?
```

- **Each message is one of:**
  - **search:** apply the changes, run the search and send the results;
  - **ask:** the request needs one detail first. The set is closed and code
    decides it from the merged search, not the model *(Claude's call)*:
    - an amount with no basis → "Is that per person, per item or per group?"
    - a budget word with no amount ("cheap", "cheaper", "a bit more") →
      "Under how much?" (mentioning the current amount if there is one);
    the bot never invents or steps an amount by itself;
  - **reset:** clear the current search ("start over", "never mind");
  - **other:** not a spot request, or too unclear to act on; reply with a
    short pointer to example requests and `/find`.
- **Changes are relative to the current search.** "What about Makati" sets
  only the area; "cheaper" or "under 200" changes only the budget; "any
  area" clears the area; a fresh full request ("gift shop in Manila")
  replaces the fields it names. Whether a message replaces or adds to tags is
  part of what the model returns.
- **Budget:** an amount without a basis triggers the basis question; "under"
  is exclusive and "up to"/"max" inclusive, matching the spot-query rules.
  "Cheap" with no number does not invent a number: the bot asks for an
  amount or offers to show everything.
- **Dates:** normal searches use today (pop-ups shown only when running, as
  with buttons). Supported date phrases: today, this weekend, or a specific
  date within the next 60 days. Pop-up requests ("pop-ups this weekend")
  set `popups_only`.
- **Values must come from the sheet.** Categories, areas and tags the model
  may use are the ones present among active spots in the current snapshot;
  anything else is dropped, and the bot says that the sheet has no such
  category, area or tag. A landmark is free text, matched only where the
  sheet's name, location or address mentions it (`explicitly_at_landmark`),
  so it never implies distance.
- **Results** are exactly the button flow's: `format_results()` text, then a
  one-line summary of the current search above it (e.g. "Cafe · Makati · up
  to PHP 300 per person · tagged vinyl") so people can see what the bot
  understood. Typed results carry the same `[New search]` button.
- **Buttons and typing stay separate** *(Claude's call)*: button state lives
  in callback data and typed state in memory; neither feeds the other.
  `/find`, `/start` and `[New search]` clear the typed search; typing in the
  middle of a button flow starts or continues the typed search; an old
  button still works as before.
- **Notice** *(Claude's call)*: the first typed reply in each conversation
  (after the memory is empty) starts with one line saying typed messages go
  to Google's Gemini, which may use and human-review them, so don't type
  anything personal, and that the bot is for adults. No consent gate.

## Conversation memory

- Per chat, the bot keeps only the current search (the same fields a
  `SpotQuery` needs) and the pending question, if any. No message text.
- Held in the bot process's memory only; never written to disk.
- Forgotten after 30 minutes without a message in that chat, on `/find` or
  `/start`, on a reset message, and when the bot restarts.
- This replaces the step-2 rule "the bot stores nothing about who messaged
  it" for typed chats; the button flow still stores nothing.

## Limits

- Per chat: at most 40 Gemini calls per hour. A typed message makes up to
  two (reading it, then writing the line), so about 20 messages.
- Whole bot: at most 10 Gemini calls per minute and 200 per day (Asia/Manila
  day), both settings, set below the free-tier quota once it's known.
- Beyond either limit the bot replies that typed messages are busy right now
  and points to `/find`; buttons keep working. Every attempted Gemini call
  counts, including ones that fail; replies that don't call Gemini don't.
  Counters live in memory and reset on restart. *(Claude's calls; no
  allowlist, since the owner wants the bot open to others.)*
- Gemini errors of any kind (missing key, rate limit, timeout, bad output)
  give the same "I can't read typed messages right now, tap /find" reply and
  are logged without message text. Reading a message times out after 15 seconds; writing the reply line
  after 10 (see `conversational-replies.md`, where a failed line is simply
  left out).

## Technical specs

- **SDK:** Google's `google-genai` Python SDK, with JSON output constrained
  by a schema. The call is `client.aio.models.generate_content` with
  `response_json_schema`, and the key is passed explicitly to the client from
  `GEMINI_API_KEY`.
- **Settings:** `GEMINI_API_KEY` (in `.env`, never logged or committed) and
  `GEMINI_MODEL` (default chosen at build time from the free-tier Flash or
  Flash-Lite models, e.g. `gemini-3.5-flash-lite`; a setting because Google
  retires models often). A missing key leaves the bot running with buttons
  only.
- **Structure:**
  - a pure module that turns the model's structured output plus the current
    search into the next search and the reply (no network, no Telegram);
  - a thin Gemini client module behind a small interface, so tests use a
    fake and never call Google;
  - an in-memory chat-memory store with expiry;
  - `telegram_bot.BotHandlers.text` uses these instead of the fixed
    fallback reply.
- **Prompt input:** the message text, the current search, today's date
  (Asia/Manila), and the sheet's current categories, areas and tags. No
  chat ID, name or other user data.
- **Help text:** adds that typed messages are sent to Google's Gemini, which
  may use them to improve its products and may have them reviewed by people,
  so don't type anything personal; and that the bot is for adults (18+).
- **Docs:** README and the local guide gain the Gemini key setup;
  `.env.example` gains `GEMINI_API_KEY` and `GEMINI_MODEL`; the architecture
  doc gains the new modules.

## Left to the builder

Module and function names; the structured-output schema shape; prompt
wording; the fixed reply templates' wording (within the rules above); how
the current-search summary line reads; logging setup.

## Open items

- Free-tier request limits per model (shown per project in AI Studio) may
  change the 20-per-hour limit.
- Serving users in the EEA, UK or Switzerland would require Gemini's paid
  tier.
