# Hosting (Vercel + Upstash + GitHub Actions) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The bot runs for free on Vercel as a Telegram webhook. Chat state, rate limits and the spot list live in Upstash Redis, and GitHub Actions copies the sheet into Upstash every 30 minutes. No credit card is involved, and nothing uses the owner's personal Google login.

**Architecture:**
- **Pure JSON codecs** turn spots and chat state into storable values.
- **A tiny Upstash REST client** sends every Redis command through its `/pipeline` endpoint. It uses `httpx`, which `python-telegram-bot` already installs.
- **Upstash-backed stores** sit beside the in-memory ones: chat memory, rate limits and spot source, with the same interfaces.
- **The Vercel entry point** is a framework-free ASGI app. It checks Telegram's secret header, builds the existing `python-telegram-bot` `Application` for each request and feeds the update through the existing `BotHandlers`.
- **New CLI options:**
  - `sync --to upstash`, which the GitHub workflow runs;
  - a `webhook set|delete|info` command, so the owner can point Telegram at Vercel or back at local polling.

**Tech Stack:**
- Python 3.11+, running on Vercel's Python runtime (3.12 by default);
- `httpx`;
- python-telegram-bot 22;
- Upstash Redis REST API;
- GitHub Actions;
- `unittest`, with `httpx.MockTransport` fakes.

**Spec:** `docs/features/hosting.md` (builds on `docs/features/ai-chat.md` and `docs/features/telegram-bot.md`)

## Global Constraints

- **No new third-party dependency beyond declaring `httpx>=0.27,<1`.** It's already installed via python-telegram-bot.
- **No secrets in the repository.** It's public.
  - Settings come from the environment: Vercel env vars, GitHub secrets, or the local `.env`.
  - The Telegram token, Gemini key, Upstash token and webhook secret are never printed or logged. Exception messages from the Upstash client never contain the token.
- **Never log message text,** as in step 3.
- **Behavior and wording stay identical to steps 1–3:** buttons, typed chat, replies, limits (20 per chat per hour, `GEMINI_MAX_PER_MINUTE` default 10, `GEMINI_MAX_PER_DAY` default 200, Asia/Manila day), and memory expiry after 1,800 seconds.
- **Upstash failures fail closed:**
  - spot list unreadable: `UNAVAILABLE_TEXT`;
  - limiter or chat state unreadable: `AI_DOWN_TEXT`, and Gemini is not called;
  - chat state can't be saved after a reply: the reply is still sent and the failure is logged;
  - `/start`, `/find` and `New search` still answer even when clearing memory fails.
- **Upstash keys all start with `dpc:`.** Every counter key gets an expiry when it's created. The spot list is one key, replaced whole with a single `SET`, with no expiry.
- **Tests never touch the network:** Telegram, Gemini, Upstash and Google are all faked.
- **Settings:**
  - `TELEGRAM_BOT_TOKEN`
  - `TELEGRAM_WEBHOOK_SECRET`: 1–256 characters of `A-Z a-z 0-9 _ -`
  - `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_MAX_PER_MINUTE`, `GEMINI_MAX_PER_DAY`
  - `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`
  - `SPOTS_SPREADSHEET_ID`
  - `GOOGLE_APPLICATION_CREDENTIALS` (path), or `GOOGLE_SERVICE_ACCOUNT_JSON` in the workflow only
- **Git:** work on branch `feat/hosting`. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Bad or missing secret header:** a webhook request with no secret header or the wrong one gets 401 and runs no handler. If `TELEGRAM_WEBHOOK_SECRET` is unset, every request is refused. → Task 5 `test_rejects_missing_or_wrong_secret`, `test_refuses_everything_when_secret_unset`.
2. **Typed replies cut off when the request ends:** in webhook mode, a typed message's reply must be sent before the HTTP response returns. If not, Vercel may freeze the instance first and the reply is lost. That's why the text handler must be blocking there. → Task 4 `test_build_application_blocking_text_handler`, Task 5 `test_text_update_is_fully_handled_before_response`.
3. **Upstash down, slow or bad token:** buttons show `UNAVAILABLE_TEXT`, typed chat shows `AI_DOWN_TEXT` and Gemini is never called, `/start` still replies, and the token never appears in errors or logs. → Task 2 `test_errors_become_store_unavailable_without_token`, Task 3 `test_failures_fail_closed`, `test_put_failure_still_replies`, `test_forget_failure_is_ignored`.
4. **Limit counting:** refused attempts never count, every counter key gets an expiry, the day bucket follows Manila time, and the per-chat, minute and day limits each refuse at their exact boundary. → Task 3 limit tests.
5. **A failing or partial sheet read:** it must leave the previous spot list untouched. Only one `SET` happens, after the whole sheet is read and parsed. The workflow never echoes secrets. → Task 4 `test_sync_to_upstash_writes_once_after_full_read`, `test_sync_failure_leaves_store_untouched`, Task 6 workflow review.

---

### Task 1: JSON codecs for spots and chat state

**Files:**
- Create: `date_plan_concierge/codec.py`
- Create: `tests/test_codec.py`

**Interfaces:**
- Consumes: `models.Spot`; `chat_logic.ChatState`, `ChatSearch`, `BASES`.
- Produces:
  - `spot_to_dict(spot: Spot) -> dict` / `spot_from_dict(data: Mapping) -> Spot`:
    - Decimals become strings;
    - dates become ISO strings;
    - `None` is kept;
    - an unknown or missing field raises `ValueError`.
  - `state_to_dict(state: ChatState) -> dict` / `state_from_dict(data: Mapping) -> ChatState`:
    - tags become a sorted list;
    - dates become a list of ISO strings or `None`;
    - budget becomes a string or `None`;
    - every `ChatSearch` field and `pending` are kept;
    - an invalid shape raises `ValueError`.
  - `snapshot_to_json(spots: Sequence[Spot], synced_at: datetime) -> str` / `snapshot_from_json(text: str) -> tuple[list[Spot], datetime]`. The value is `{"synced_at": iso, "spots": [...]}`, and anything malformed raises `ValueError`.

- [ ] **Step 1: Write the failing tests in `tests/test_codec.py`**
  - `test_spot_round_trip`: run three spots through `spot_from_dict(spot_to_dict(s)) == s`. Use `make_spot`, including one with Decimal min/max, temporary start/end dates and `last_verified_on`, and one with all optional fields `None`.
  - `test_state_round_trip`:
    - a `ChatState(ChatSearch(category="Cafe", area="BGC", landmark="Rockwell", tags=frozenset({"vinyl","coffee"}), popups=True, dates=(date(2026,12,19), date(2026,12,20)), budget=Decimal("300"), basis="per person", inclusive=False), pending="basis")` round-trips;
    - so does `ChatState()`.
  - `test_snapshot_round_trip`: the spots list and the `synced_at` datetime (timezone-aware UTC) come back equal.
  - `test_invalid_shapes_raise_value_error`, with `subTest` over:
    - non-JSON text;
    - a JSON list;
    - a missing `spots`;
    - a spot missing `id`;
    - a state with a `budget` of `"lots"`;
    - a state with `dates: "today"`;
    - a state with `tags: "vinyl"`.

- [ ] **Step 2: Run them to verify they fail**

Run `python -m unittest tests.test_codec -v`. Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `date_plan_concierge/codec.py`.** It's pure: no I/O and no network imports.

- [ ] **Step 4: Run the full suite**

Run `python -m unittest`. Expected: OK, with the 4 new tests.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/codec.py tests/test_codec.py
git commit -m "feat(store): add JSON codecs for spots and chat state"
```

---

### Task 2: Upstash REST client

**Files:**
- Modify: `pyproject.toml` (add `"httpx>=0.27,<1"` to dependencies)
- Create: `date_plan_concierge/upstash.py`
- Create: `tests/fake_upstash.py`, `tests/test_upstash.py`

**Interfaces:**
- Produces:
  - `StoreUnavailable(OSError)`. Its message is a short reason, such as `"HTTP 401"`, `"ConnectTimeout"` or `"command error"`. It never contains the URL's credentials, the token or response bodies.
  - `UpstashClient(url: str, token: str, *, timeout: float = 5.0, http: httpx.Client | None = None)`:
    - `pipeline(commands: Sequence[Sequence[str | int]]) -> list[object]`;
    - POSTs the JSON array to `f"{url.rstrip('/')}/pipeline"` with `Authorization: Bearer <token>`;
    - returns each entry's `result`.
    - It raises `StoreUnavailable(...) from None` on:
      - any `httpx.HTTPError`;
      - a non-200 status;
      - a body that isn't a JSON list of the same length;
      - any entry carrying `error`.
  - `UpstashClient.from_env(environ: Mapping[str, str] = os.environ) -> UpstashClient | None`: returns `None` when either `UPSTASH_REDIS_REST_URL` or `UPSTASH_REDIS_REST_TOKEN` is missing or blank.
  - `tests/fake_upstash.py`: `FakeRedis(clock)` plus `transport(fake) -> httpx.MockTransport`.
    - It implements `GET`, `SET` (with optional `EX n`), `DEL`, `INCR` and `EXPIRE` with expiry against the injected clock.
    - It records the commands it receives and checks the bearer token.
    - It can be told to fail: it then answers with HTTP 500, or raises `httpx.ConnectTimeout`.

- [ ] **Step 1: Write the failing tests in `tests/test_upstash.py`**
  - `test_pipeline_sends_commands_and_returns_results`:
    - `[["SET","dpc:a","1"],["GET","dpc:a"],["INCR","dpc:n"]]` returns `["OK","1",1]`;
    - the request goes to `/pipeline` with the bearer header.
  - `test_errors_become_store_unavailable_without_token`, with `subTest` over HTTP 401, HTTP 500, `ConnectTimeout`, a non-JSON body, a body of the wrong length, and an entry `{"error": "WRONGTYPE"}`. Each raises `StoreUnavailable`, and neither the token `"SECRET-TOKEN"` nor the URL's host appears in `str(error)`.
  - `test_from_env`: both settings present give a client; either one missing or blank gives `None`.

- [ ] **Step 2: Run them to verify they fail**

Run `python -m unittest tests.test_upstash -v`. Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement it, and declare `httpx` in `pyproject.toml`.**

- [ ] **Step 4: Run the full suite**

Run `python -m unittest`. Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml date_plan_concierge/upstash.py tests/fake_upstash.py tests/test_upstash.py
git commit -m "feat(store): add a minimal Upstash REST client"
```

---

### Task 3: Upstash-backed chat memory, rate limits and spot source

**Files:**
- Create: `date_plan_concierge/cloud_store.py`
- Modify: `date_plan_concierge/chat_service.py`
- Modify: `date_plan_concierge/telegram_bot.py` (the forget guard only)
- Create: `tests/test_cloud_store.py`
- Modify: `tests/test_chat_service.py`, `tests/test_telegram_bot.py`

**Interfaces:**
- Consumes: Task 1's codecs; Task 2's `UpstashClient`, `StoreUnavailable` and `FakeRedis`.
- Produces, in `cloud_store.py`:
  - `UpstashChatMemory(client, ttl_seconds: int = 1800)`:
    - `get(chat_id) -> ChatState | None` reads `GET dpc:chat:{id}`. A missing key gives `None`. An undecodable value is deleted and gives `None`.
    - `put(chat_id, state)` runs `SET dpc:chat:{id} <json> EX 1800`.
    - `clear(chat_id)` runs `DEL`.
  - `UpstashRateLimits(client, per_chat_per_hour: int = 20, per_minute: int = 10, per_day: int = 200, clock=time.time, today_fn=...)`, providing `try_acquire(chat_id) -> bool`, with fixed windows:
    - keys:
      - `dpc:rl:chat:{id}:{int(clock()//3600)}`, expiring after 3600 s;
      - `dpc:rl:min:{int(clock()//60)}`, expiring after 60 s;
      - `dpc:rl:day:{today_fn().isoformat()}`, expiring after 172800 s;
    - one pipeline `GET`s all three. If any is at or over its limit, it returns `False` and writes nothing;
    - otherwise a second pipeline runs `INCR` and `EXPIRE` on each key, and it returns `True`.
    - *(A small race between serverless copies is accepted: the spec allows fixed windows and approximate counts.)*
  - `UpstashSpotSource(client, key: str = "dpc:spots")`:
    - `save(spots, synced_at)` runs one `SET`;
    - `load() -> list[Spot]` raises `StoreUnavailable` when the key is missing, and turns a codec `ValueError` into `StoreUnavailable("bad snapshot")`;
    - `synced_at() -> datetime | None`.
- In `chat_service.py`:
  - type `memory` and `limits` against small `Protocol`s, which the in-memory classes already satisfy;
  - in `_reply_locked`, a `memory.put` or `memory.clear` that raises is logged as `logger.warning("Could not save chat state: %s", type(exc).__name__)`, and the rendered screen is still returned;
  - `forget` swallows and logs store failures the same way.
- In `telegram_bot.py`, `BotHandlers._forget` never lets a store failure stop `/start`, `/find` or `New search` from replying. Guard it there, or rely on `ChatService.forget`; either way, test it at the handler.

- [ ] **Step 1: Write the failing tests**

In `tests/test_cloud_store.py`, use `FakeRedis` with a settable clock:
- `test_memory_round_trip_and_expiry`:
  - after `put` at t=0, `get` returns the state at 1799 and `None` at 1800;
  - the `SET` carries `EX 1800`;
  - `clear` removes it.
- `test_memory_bad_value_is_dropped`: a raw `"not json"` at the key gives `None`, and the key is deleted.
- `test_per_chat_limit_fixed_window`: with `per_chat_per_hour=2`, chat 1 gets T, T, F, and chat 2 gets T. At the next hour bucket, chat 1 gets T.
- `test_minute_and_day_limits`:
  - `per_minute=2`: T, T, F, then T in the next minute bucket;
  - `per_day=2` with a mutable `today_fn`: T, T, F, then T the next day.
- `test_refused_attempts_do_not_count`: with `per_minute=1`, T then F. The minute counter stays at 1, and the refused call sent no `INCR`.
- `test_every_counter_gets_an_expiry`: after one allowed attempt, all three `dpc:rl:*` keys have an expiry, and none are left without one.
- `test_spot_source_round_trip_and_missing`:
  - `save` then `load` returns the spots, and `synced_at` returns the time;
  - a missing key raises `StoreUnavailable`;
  - a corrupt value raises `StoreUnavailable`.
- `test_failures_fail_closed`: with the fake set to fail, `get`, `put`, `try_acquire` and `load` all raise `StoreUnavailable`.

In `tests/test_chat_service.py`:
- `test_put_failure_still_replies`: a memory whose `put` raises `StoreUnavailable` gets the normal results screen, and a warning is logged without the message text.
- `test_forget_failure_is_ignored`: a memory whose `clear` raises; `forget(1)` doesn't raise.

In `tests/test_telegram_bot.py`:
- `test_start_replies_even_if_forget_fails`: the chat service's `forget` raises, and `/start` still sends the first screen.

- [ ] **Step 2: Run them to verify they fail**

Run `python -m unittest tests.test_cloud_store tests.test_chat_service tests.test_telegram_bot -v`. Expected: ImportError plus the new failures.

- [ ] **Step 3: Implement it.**

- [ ] **Step 4: Run the full suite**

Run `python -m unittest` and `python -W error::ResourceWarning -m unittest`. Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/cloud_store.py date_plan_concierge/chat_service.py date_plan_concierge/telegram_bot.py tests/test_cloud_store.py tests/test_chat_service.py tests/test_telegram_bot.py
git commit -m "feat(store): keep chat state, limits and spots in Upstash"
```

---

### Task 4: Shared settings, `sync --to upstash`, `webhook` command, blocking-text option

**Files:**
- Create: `date_plan_concierge/settings.py`
- Modify: `date_plan_concierge/cli.py`, `date_plan_concierge/telegram_bot.py`
- Modify: `tests/test_concierge.py`, `tests/test_telegram_bot.py`; create `tests/test_settings.py`

**Interfaces:**
- Produces, in `settings.py` (moved out of `cli.py`, where `cli` keeps working through the import; keep the name `cli._today_in_manila` if tests or callers use it):
  - `today_in_manila() -> date`
  - `positive_int_setting(name: str, default: int, environ: Mapping[str, str] = os.environ) -> int`, raising the existing `f"{name} must be a positive whole number."`
  - `GeminiSettings(api_key: str, model: str, per_minute: int, per_day: int)`, a frozen dataclass
  - `gemini_settings(environ=os.environ) -> GeminiSettings | None`, which is `None` when `GEMINI_API_KEY` is blank, with the existing defaults
  - `webhook_secret(environ=os.environ) -> str | None`. It's `None` when blank, and raises `ValueError("TELEGRAM_WEBHOOK_SECRET must be 1-256 letters, digits, _ or -.")` when it's malformed.
- In `telegram_bot.py`:
  - `build_application(token: str, load_spots: Callable[[], list[Spot]], today_fn, chat=None, *, block_text: bool = False, updater: bool = True) -> Application`:
    - it takes a loader instead of a database path;
    - `run()` passes `spot_loader(database)`;
    - `block_text=True` registers the text handler as blocking;
    - `updater=False` builds with `.updater(None)`.
- In `cli.py`:
  - **`sync`** gains `--to {sqlite,upstash}`, default `sqlite`.
    - With `upstash`, it requires `UpstashClient.from_env()`. Otherwise it raises `ValueError("Set UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN to sync to Upstash.")`.
    - It reads the whole sheet first, then makes one `UpstashSpotSource.save(spots, datetime.now(timezone.utc))` call.
    - It prints `Synced N listings to Upstash`.
    - A `StoreUnavailable` exits 2 with `Error: Upstash unavailable (<reason>)`.
  - **New subcommand `webhook {set,delete,info}`:**
    - `set URL`:
      - requires `TELEGRAM_BOT_TOKEN` and a valid `TELEGRAM_WEBHOOK_SECRET`;
      - the URL must start with `https://`;
      - calls `Bot.set_webhook(url, secret_token=secret, allowed_updates=["message", "callback_query"])`;
      - prints `Webhook set to URL`.
    - `delete` calls `Bot.delete_webhook()` and prints `Webhook removed; you can run the bot locally again.`
    - `info` prints only the URL, `pending_update_count` and `last_error_message`, never the token.
    - Telegram errors exit 2 with `Error: Telegram request failed: <type name>`.
    - Add `"webhook"` to `main`'s pre-CSV command set.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_settings.py`:
    - `positive_int_setting`: blank gives the default, `"5"` gives 5, and `"0"`, `"-1"`, `"lots"` and `"٣"` each raise;
    - `gemini_settings`: `None` without a key, otherwise defaults plus overrides;
    - `webhook_secret`: blank gives `None`, a valid value is returned, and `"has space"` and a 257-character value raise.
  - `tests/test_telegram_bot.py`:
    - update the three existing `build_application` calls to pass a loader;
    - `test_build_application_blocking_text_handler`:
      - the default text handler has `block is False`;
      - with `block_text=True` it has `block is True`;
      - with `updater=False`, `app.updater is None`.
  - `tests/test_concierge.py`, patching `UpstashClient.from_env` to return a client on `FakeRedis`, and `load_spots_from_sheet`:
    - `test_sync_to_upstash_writes_once_after_full_read`: the fake records exactly one `SET dpc:spots`, and stdout says `Synced 2 listings to Upstash`.
    - `test_sync_failure_leaves_store_untouched`: the sheet loader raises `RuntimeError`, the exit is 2, and the previously saved snapshot is unchanged.
    - `test_sync_to_upstash_requires_settings`: the exit is 2 with the message.
    - `test_webhook_set_delete_info`, patching `telegram.Bot` methods with `AsyncMock`:
      - `set` passes `secret_token` and `allowed_updates`;
      - a non-https URL exits 2;
      - a missing secret exits 2;
      - `info` output contains no token;
      - a `TelegramError` exits 2 with the type name.

- [ ] **Step 2: Run them to verify they fail**

Run `python -m unittest tests.test_settings tests.test_telegram_bot tests.test_concierge -v`.

- [ ] **Step 3: Implement it.**

- [ ] **Step 4: Run the full suite**

Run `python -m unittest` and `python -W error::ResourceWarning -m unittest`. Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/settings.py date_plan_concierge/cli.py date_plan_concierge/telegram_bot.py tests/test_settings.py tests/test_telegram_bot.py tests/test_concierge.py
git commit -m "feat(cli): sync to Upstash and manage the Telegram webhook"
```

---

### Task 5: Vercel webhook entry point

**Files:**
- Create: `date_plan_concierge/webhook_app.py`
- Create: `api/telegram.py`
- Create: `vercel.json`, only if Vercel's current docs require it to route `/api/telegram`. Otherwise skip it.
- Create: `tests/test_webhook_app.py`

**Interfaces:**
- Consumes:
  - Task 3: `UpstashChatMemory`, `UpstashRateLimits`, `UpstashSpotSource`;
  - Task 4: `settings.*`, `build_application(..., block_text=True, updater=False)`;
  - `chat_service.ChatService`, `gemini_reader.GeminiReader`, `telegram_bot.configure_logging`.
- Produces:
  - `create_app(environ: Mapping[str, str] = os.environ, *, build=None) -> ASGI callable`.
    - `build`, used by tests, is an injectable factory returning an object with async `__aenter__`/`__aexit__` and `process_update(update)`, plus a `bot`. By default it calls `build_application`.
  - Behavior:
    - It handles ASGI `lifespan` by acknowledging startup and shutdown.
    - Only `POST` is accepted; anything else gets 405.
    - The `x-telegram-bot-api-secret-token` header is compared with `hmac.compare_digest` against `settings.webhook_secret(environ)`. A missing secret setting, a missing header or a mismatch gets 401, and nothing is built.
    - The body must be valid JSON with an `update_id`. If not, it gets 400.
    - For each request it:
      1. constructs the stores, the `ChatService` (only when `gemini_settings` is not `None`) and the `Application` fresh. Nothing is shared across requests, so no client is tied to an earlier event loop;
      2. runs `async with app:` and `await app.process_update(Update.de_json(body, app.bot))`;
      3. responds `200 ok`.
    - Any exception while handling is logged with `logger.exception` (never the body), and it still answers `200` so Telegram doesn't retry forever.
    - At first use, it calls `configure_logging(token, gemini_key, upstash_token, webhook_secret)`, skipping blanks.
    - A missing `TELEGRAM_BOT_TOKEN` or missing Upstash settings makes every request log `"bot is not configured"` and return 500.
  - `api/telegram.py`:
    - puts the repository root on `sys.path` if the package isn't importable;
    - exposes `app = create_app()`;
    - that's all it does.

- [ ] **Step 1: Write the failing tests in `tests/test_webhook_app.py`**

Drive the ASGI app directly with a tiny helper: send `http.request`, collect `http.response.start` and the body. Use a fake `build` that records the updates it processes and the order of enter and exit.
- `test_rejects_missing_or_wrong_secret`, with `subTest` over no header and a wrong header: both get 401, and `build` is never called.
- `test_refuses_everything_when_secret_unset`: no `TELEGRAM_WEBHOOK_SECRET` gives 401 even with a header.
- `test_rejects_non_post_and_bad_json`: GET gives 405, and a non-JSON body or a JSON body without `update_id` gives 400.
- `test_valid_update_is_processed_and_returns_200`: the fake receives one update, with enter → process → exit in that order, and the response is 200.
- `test_text_update_is_fully_handled_before_response`, an end-to-end check with real pieces:
  - a real `build_application(..., block_text=True, updater=False)`;
  - the bot's network calls (`get_me`, `send_message`) patched with `AsyncMock`, plus `initialize`/`shutdown` patched;
  - `FakeRedis` for the stores and a fake reader returning `{"intent": "other"}`.

  A text update must have `send_message` awaited before the ASGI response completes.
- `test_handler_exception_still_returns_200_without_body_in_logs`: the fake's `process_update` raises. The response is 200, and the logs don't contain the message text.
- `test_unconfigured_returns_500`: a missing token returns 500.

- [ ] **Step 2: Run them to verify they fail**

Run `python -m unittest tests.test_webhook_app -v`.

- [ ] **Step 3: Implement `webhook_app.py` and `api/telegram.py`.** Before implementing, confirm the entry-point layout against Vercel's current Python runtime docs (https://vercel.com/docs/functions/runtimes/python): files in `api/` exposing a top-level `app` ASGI callable, with dependencies read from `pyproject.toml`. Record what you confirmed in your report.

- [ ] **Step 4: Run the full suite**

Run `python -m unittest` and `python -W error::ResourceWarning -m unittest`. Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/webhook_app.py api/telegram.py tests/test_webhook_app.py
git commit -m "feat(webhook): serve Telegram updates from a Vercel function"
```
(Add `vercel.json` to that commit only if you created it.)

---

### Task 6: Sync workflow, setup guide, docs

**Files:**
- Create: `.github/workflows/sync-spots.yml`
- Create: `docs/guides/deploy-vercel-upstash.md`
- Modify:
  - `README.md`
  - `docs/guides/run-local-prototype.md`
  - `docs/architecture/local-prototype.md`
  - `docs/features/hosting.md`
  - `.env.example`

**Interfaces:**
- Consumes: Task 4's `sync --to upstash` and `webhook` commands; Task 5's endpoint path `/api/telegram`.

- [ ] **Step 1: Write the workflow `.github/workflows/sync-spots.yml`**
  - Triggers: `schedule: - cron: "*/30 * * * *"` and `workflow_dispatch`.
  - Set `permissions: contents: read` and `concurrency: sync-spots`.
  - Steps:
    1. checkout;
    2. `actions/setup-python` with Python `3.12`;
    3. `pip install .`;
    4. write `${{ secrets.GOOGLE_SERVICE_ACCOUNT_JSON }}` to `$RUNNER_TEMP/sa.json` through an `env:` variable and `printf '%s' "$SA_JSON" > "$RUNNER_TEMP/sa.json"`, then `chmod 600`. Never `echo` a secret, and never use `set -x`;
    5. run `python -m date_plan_concierge sync --to upstash`, with these env vars:
       - `GOOGLE_APPLICATION_CREDENTIALS=$RUNNER_TEMP/sa.json`
       - `SPOTS_SPREADSHEET_ID`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, from secrets;
    6. a final `if: always()` step deletes the key file.

- [ ] **Step 2: Write the setup guide `docs/guides/deploy-vercel-upstash.md`**

It's for the owner, in plain language, as numbered steps. Use the doc headers: `Status: Complete`, `Last Updated: 2026-12-14`. Cover:
1. What's already done: the bot's Google account, the Gemini key, the `sheet-reader` service account and the shared sheet.
2. **Upstash:** sign in with the bot's Google account, create a free Redis database, and copy the REST URL and token. No payment method. Never upgrade.
3. **GitHub:** under Settings → Secrets and variables → Actions, add the four secrets. Paste the whole JSON key file as `GOOGLE_SERVICE_ACCOUNT_JSON`.
4. **Run "Sync spots"** by hand from the Actions tab and check that it succeeded.
5. **Vercel:**
   - import the repo, keeping the Hobby plan;
   - add `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `GEMINI_API_KEY`, `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN`;
   - deploy, and note the URL;
   - include how to make a random secret: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
6. **Point Telegram at the deployment:**
   - put the same secret in local `.env`;
   - run `python -m date_plan_concierge webhook set https://<project>.vercel.app/api/telegram`;
   - then `webhook info`;
   - then message the bot.
7. **Switching back to running locally:** `webhook delete`, then `bot`. Then `webhook set` again to return to Vercel.
8. **Where to look when something's wrong:**
   - Vercel's function logs;
   - the GitHub Actions run history (GitHub emails about failed runs);
   - `webhook info`'s last error.
9. **Limits and caveats:**
   - Upstash's free monthly commands;
   - GitHub may delay scheduled runs, and disables them after 60 days without repo activity (re-enable them in the Actions tab);
   - Vercel Hobby is for non-commercial use only;
   - Gemini's free-tier terms, as already documented.

- [ ] **Step 3: Update the other docs**
  - `README.md` and `docs/guides/run-local-prototype.md`: add a short "Running online" section linking the guide, plus `sync --to upstash` and the `webhook` command.
  - `docs/architecture/local-prototype.md`: rows for `codec`, `upstash`, `cloud_store`, `settings` and `webhook_app`, plus the online flow line "Telegram → Vercel `api/telegram.py` → webhook_app → BotHandlers → Upstash stores / Gemini".
  - `docs/features/hosting.md`: set `Status: Complete`.
  - `.env.example`: add commented `# TELEGRAM_WEBHOOK_SECRET=`, `# UPSTASH_REDIS_REST_URL=`, `# UPSTASH_REDIS_REST_TOKEN=` and `# GOOGLE_APPLICATION_CREDENTIALS=/path/outside/the/repo/sheet-reader.json`.
  - Set `Last Updated: 2026-12-14` wherever you edit.

- [ ] **Step 4: Verify**
  - Run `python -m unittest`. Expected: OK.
  - Run `python -c "import yaml,sys; yaml.safe_load(open('.github/workflows/sync-spots.yml'))"` if PyYAML is available. Otherwise run `python -c "import json"` and read the YAML carefully.
  - Run `grep -nE "echo .*secrets|set -x" .github/workflows/sync-spots.yml`. Expected: no output.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/sync-spots.yml docs/guides/deploy-vercel-upstash.md README.md docs/guides/run-local-prototype.md docs/architecture/local-prototype.md docs/features/hosting.md .env.example
git commit -m "docs: add Upstash sync workflow and Vercel deployment guide"
```
