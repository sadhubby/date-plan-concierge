# Conversational Replies Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Typed searches take a price range (minimum and maximum). Gemini writes a short line above each typed reply and answers follow-up questions about the results shown. Results use Telegram HTML formatting, with an optional "Open in Maps" link.

**Architecture:**
- `matching.classify_price` and `search.SpotQuery` learn an optional minimum.
- `chat_logic` carries it through `Reading` → `ChatSearch` → `SpotQuery`, and adds the `question` intent and the last shown search (`ChatState.shown`).
- A new pure module `chat_reply.py` builds the writer's prompt and checks its text.
- `gemini_reader.py` gains `GeminiWriter`, so it stays the only module that talks to Google.
- `ChatService` makes the second call and passes the line to `render_turn`.
- `bot_text.format_results` emits HTML, and the Telegram application defaults to HTML parse mode.

**Tech Stack:**
- Python 3.11+
- `python-telegram-bot` (`Defaults`, `ParseMode.HTML`)
- `google-genai`
- `unittest`. Run the tests with `python -m unittest`; there is no pytest.

**Spec:** `docs/features/conversational-replies.md`

## Global Constraints

- No new dependencies.
- `chat_logic.py`, `chat_reply.py`, `bot_text.py` and `bot_flow.py` import nothing from `telegram` or `google`, and do no I/O.
- **Every `Screen.text` is valid Telegram HTML.** Any text from the sheet, the user or Gemini goes through `html.escape` before it enters a screen. Fixed texts contain no `<`, `>` or `&`. The only tags used are `<b>`, `<i>` and `<a href="…">`.
- Gemini's line is plain text. It is escaped at render, never carries formatting, and is never logged.
- Message text, prompts, Gemini output, the Gemini key and the Telegram token are never logged. Failures log only a short reason, for example `type(exc).__name__`.
- Tests never call Google or Telegram.
- The writer's timeout is 10 seconds; the reader's stays 15. The per-chat limit default goes from 20 to 40 calls per hour in both `RateLimits` and `UpstashRateLimits`. The per-minute (10) and per-day (200) limits don't change.
- The writer's line is cut to 300 characters. It is dropped if it contains `http`, `www.` or `t.me` (case-insensitive) or is empty after stripping.
- Data saved by the current release must still load:
  - Upstash spots without `map_link` load with `map_link=""`.
  - Upstash chat states without `budget_min`, `min_inclusive` or `shown` load with `None`, `True` and `None`.
- New fixed text, verbatim: `QUESTION_DOWN_TEXT = "I can't answer questions right now. Your search is still saved, so type a change or tap /find."`

## Review Focus

1. **Sheet or user text with `&`, `<` or `>`** (e.g. "Hooga Listening Room & Cafe", a landmark typed as `<b>`) must show literally, and Telegram must accept the message. Tested in Task 4.
2. **Gemini output with HTML or a URL** must never become markup or a link. Tested in Task 6.
3. **Snapshots and chat states saved before the deploy** must still load on Vercel, without "spot list unavailable" or a wiped conversation. Tested in Tasks 2, 3 and 5.
4. **A question while a clarification is pending** ("which is cheapest?" right after "per person or per item?") must use the last shown results and keep the pending question. Tested in Task 5.
5. **The writer failing or being refused a limit slot** must leave results exactly as without the writer, never as `BUSY_TEXT`. Tested in Task 6.

---

### Task 1: Price ranges in matching and search

**Files:**
- Modify: `date_plan_concierge/matching.py` (`classify_price`)
- Modify: `date_plan_concierge/search.py` (`SpotQuery`, `search`)
- Test: `tests/test_concierge.py`, `tests/test_search.py`

**Interfaces:**
- Produces: `classify_price(spot, budget: Decimal | None, requested_basis: str, *, inclusive: bool = True, minimum: Decimal | None = None, min_inclusive: bool = True) -> PriceClassification`
- Produces: `SpotQuery.budget_min: Decimal | None = None` and `SpotQuery.min_inclusive: bool = True`. The basis check raises `ValueError` when either `budget` or `budget_min` is set without a basis.

- [ ] **Step 1: Write failing tests** in `tests/test_concierge.py`, using `make_spot` from `tests/factories.py`:
  - `test_minimum_worked_example`: with `budget=1000`, `minimum=500`, `min_inclusive=False` and basis "per item":
    - 500–1000 → `"possible"`;
    - 100–500 → `"no_match"`;
    - 625–1000 → `"definite"`.
  - `test_inclusive_minimum_counts_equal_amount`: with `minimum=500` and `min_inclusive=True`, 500–1000 → `"definite"`.
  - `test_minimum_only`: with `budget=None` and `minimum=1500`:
    - 2000–3000 → `"definite"`;
    - 1000–2000 → `"possible"`;
    - 500–1000 → `"no_match"`.
  - `test_one_sided_prices_with_minimum`: with `minimum=500` and `min_inclusive=True`:
    - `min=None, max=400` → `"no_match"`;
    - `min=None, max=800` → `"possible"`;
    - `min=300, max=None` → `"possible"`.
  - `test_maximum_only_unchanged`: the existing `classify_price` tests pass unmodified. Add one for `min=None, max=400, budget=300` → `"no_match"`.

- [ ] **Step 2: Write failing tests** in `tests/test_search.py`:
  - `test_query_with_minimum_requires_basis`: `SpotQuery(budget_min=Decimal("500"))` raises `ValueError`.
  - `test_search_minimum_notes`: a possible match that crosses only the minimum has the notes `("price range crosses your minimum",)`. One that crosses only the maximum keeps `("price range crosses budget",)`.

- [ ] **Step 3: Run to confirm failure.** Run `python -m unittest tests.test_concierge tests.test_search`. Expected: the new tests fail.

- [ ] **Step 4: Implement `classify_price`** with this rule. A missing end is unknown, never assumed:

```python
def under_max(x): return budget is None or (x <= budget if inclusive else x < budget)
def over_min(x): return minimum is None or (x >= minimum if min_inclusive else x > minimum)
# after the existing basis and both-missing checks; lo/hi = min/max_spend_php
if lo is not None and not under_max(lo): return "no_match"
if lo is None and not under_max(hi): return "no_match"
if hi is not None and not over_min(hi): return "no_match"
max_ok = budget is None or (hi is not None and under_max(hi))
min_ok = minimum is None or (lo is not None and over_min(lo))
return "definite" if max_ok and min_ok else "possible"
```

- [ ] **Step 5: Update `SpotQuery` and `search()`.**
  - `search()` treats a query with neither bound as "no budget".
  - It passes both bounds to `classify_price`.
  - For `"possible"` it builds notes: add "price range crosses your minimum" when a minimum is set and `lo` doesn't pass it, and "price range crosses budget" when a maximum is set and `hi` doesn't pass it.

- [ ] **Step 6: Run the full suite.** Run `python -m unittest`. Expected: all tests pass.

- [ ] **Step 7: Commit**

```bash
git add date_plan_concierge/matching.py date_plan_concierge/search.py tests/test_concierge.py tests/test_search.py
git commit -m "feat(search): filter by a minimum price as well as a maximum"
```

### Task 2: Price ranges in typed chat

**Files:**
- Modify: `date_plan_concierge/chat_logic.py`:
  - `Reading`, `READING_SCHEMA`, `parse_reading`, `ChatSearch`, `apply_reading`;
  - `to_query`, `budget_phrase`, `SYSTEM_INSTRUCTION`, `build_prompt`.
- Modify: `date_plan_concierge/codec.py` (`state_to_dict`, `state_from_dict`)
- Test: `tests/test_chat_logic.py`, `tests/test_codec.py`

**Interfaces:**
- Consumes: `SpotQuery.budget_min` and `SpotQuery.min_inclusive` (Task 1).
- Produces: `Reading.min_amount: Decimal | None` and `Reading.min_comparison: str | None`, which is one of `("over", "from")`.
- Produces: `ChatSearch.budget_min: Decimal | None = None` and `ChatSearch.min_inclusive: bool = True`.

- [ ] **Step 1: Write failing tests** in `tests/test_chat_logic.py`:
  - `test_parse_min_amount`: `{"intent": "search", "min_amount": 500, "min_comparison": "over"}` parses to `min_amount=Decimal("500")` and `min_comparison="over"`. A negative or over-10,000,000 `min_amount` raises `ValueError`. So does `min_comparison="above"`.
  - `test_apply_range`: a reading with `amount=1000`, `comparison="up_to"`, `min_amount=500`, `min_comparison="over"` and `basis="per item"` gives `budget=1000`, `inclusive=True`, `budget_min=500`, `min_inclusive=False` and kind `"results"`.
  - `test_apply_min_without_basis_asks_basis`: `min_amount` alone with no basis gives kind `"ask_basis"`.
  - `test_new_max_keeps_min`: from a state with `budget_min=500`, a reading with only `amount=800` keeps `budget_min=500`.
  - `test_clear_budget_clears_both_ends`: `clear=["budget"]` resets `budget`, `budget_min`, `basis`, `inclusive` and `min_inclusive`.
  - `test_budget_phrase_ranges` checks each of these:
    - both bounds inclusive → `"PHP 500–1,000 per item"` (with an en dash);
    - `budget_min` exclusive plus `budget` inclusive → `"over PHP 500, up to PHP 1,000 per item"`;
    - minimum only, inclusive → `"from PHP 1,500 per person"`;
    - minimum only, exclusive → `"over PHP 500 per item"`;
    - maximum only → unchanged, `"up to PHP 1,000 per item"`.
  - `test_to_query_passes_minimum` and `test_build_prompt_includes_minimum`: `current_search` has `budget_min` (a string or `null`) and `min_inclusive`.
  - `test_instruction_mentions_min_amount`: `SYSTEM_INSTRUCTION` contains `"min_amount"`, `"over"` and `"from"`.

- [ ] **Step 2: Write failing tests** in `tests/test_codec.py`:
  - `test_state_round_trips_minimum`;
  - `test_old_state_without_minimum_loads`: a dict without the `budget_min` and `min_inclusive` keys loads with `None` and `True`.

- [ ] **Step 3: Run to confirm failure.** Run `python -m unittest tests.test_chat_logic tests.test_codec`.

- [ ] **Step 4: Implement.**
  - Generalize `_amount(data)` to `_amount(data, key)`.
  - Add `min_amount` and `min_comparison` to the schema. Add the rules to `SYSTEM_INSTRUCTION`:
    - "above", "over" or "more than" → `min_comparison` `"over"`;
    - "at least", "from", "starting at", or the low end of "X to Y" / "between X and Y" → `"from"`;
    - a fresh request that states a budget puts `budget` in `clear`;
    - example: "a maximum of 1000 but above 500" → `amount` 1000 `up_to`, `min_amount` 500 `over`.
  - In `apply_reading`:
    - `min_amount` sets `budget_min` and `min_inclusive = min_comparison != "over"`;
    - kind is `ask_basis` when either bound is set and `basis` is `None`;
    - kind is `ask_amount` only when `budget_word` is set and neither amount was given.

- [ ] **Step 5: Run the full suite.** Run `python -m unittest`. Expected: all tests pass.

- [ ] **Step 6: Commit** with the message `feat(chat): understand price ranges in typed searches`.

### Task 3: Optional `map_link` column

**Files:**
- Modify: `date_plan_concierge/models.py`. Add `map_link: str = ""` as the last field of `Spot`.
- Modify: `date_plan_concierge/spot_parser.py`. Add `OPTIONAL_HEADERS = ("map_link",)` and read it when present.
- Modify: `date_plan_concierge/repository.py`. Add a `map_link TEXT NOT NULL DEFAULT ''` column. `replace_spots` runs `DROP TABLE IF EXISTS spots` before creating the table.
- Modify: `date_plan_concierge/codec.py`. `spot_from_dict` accepts the field set with or without `map_link`.
- Test: `tests/test_concierge.py` (parser), the repository tests where they live (`grep -l replace_spots tests`), `tests/test_codec.py`

**Interfaces:**
- Produces: `Spot.map_link: str`, which is `""` when absent.

- [ ] **Step 1: Write failing tests:**
  - `test_parser_reads_optional_map_link`: with the column, the value is read.
  - `test_parser_without_map_link_column`: without the column, the value is `""`.
  - `test_replace_spots_upgrades_old_table`: create a `spots` table with the old columns, call `replace_spots`, then `load_spots`. `map_link` round-trips.
  - `test_snapshot_without_map_link_loads`: a spot dict with no `map_link` key decodes with `map_link == ""`.
  - `test_snapshot_with_unknown_field_rejected`: an extra key still raises `ValueError`.

- [ ] **Step 2: Run to confirm failure.** Run `python -m unittest`.

- [ ] **Step 3: Implement.** Add a line to `.env.example` or the README only if they list the sheet columns; check with `grep -rn address_or_map_link README.md docs`.

- [ ] **Step 4: Run the full suite.** Run `python -m unittest`. Expected: all tests pass.

- [ ] **Step 5: Commit** with the message `feat(sheet): read an optional map_link column`.

### Task 4: HTML-formatted results

**Files:**
- Modify: `date_plan_concierge/bot_text.py`:
  - `_format_spot` and `format_results`;
  - add `plain_text`.
- Modify: `date_plan_concierge/chat_logic.py`. In `render_turn`, escape the dropped notes and wrap the summary line in `<i>`.
- Modify: `date_plan_concierge/telegram_bot.py`. In `build_application`, set `.defaults(Defaults(parse_mode=ParseMode.HTML))` on the builder.
- Modify: `date_plan_concierge/cli.py`. The `chat` command prints `plain_text(screen.text)`.
- Test: `tests/test_bot_text.py`, `tests/test_chat_logic.py`, `tests/test_telegram_bot.py`, `tests/test_bot_flow.py`

**Interfaces:**
- Consumes: `Spot.map_link` (Task 3).
- Produces: `format_results(...)`. Its signature is unchanged, and it now returns HTML.
- Produces: `plain_text(html_text: str) -> str`. It strips tags, unescapes entities, and turns `<a href="U">L</a>` into `L: U`.
- Produces: `shown_candidates(result: SearchResult, limit: int = 10) -> list[tuple[Match, str]]`. This is the `(match, label)` list `format_results` already builds, where label is `""`, `"Might fit"` or `"Check price"`. Task 6 uses it.

- [ ] **Step 1: Write failing tests** in `tests/test_bot_text.py`. Replace the plain-text expectations with:
  - `test_spot_block_html`: a spot named "Hooga Listening Room & Cafe" in area "Makati", priced 500–1000 per item, with location detail "Inside <Jupiter>" and address "Jupiter, Makati", renders as:

    ```
    <b>Hooga Listening Room &amp; Cafe</b> · Makati
    PHP 500-1,000 per item
    <i>Inside &lt;Jupiter&gt;</i>
    Jupiter, Makati
    ```

  - `test_might_fit_label_on_price_line`: the price line reads `Might fit: PHP 100-700 per item (price range crosses budget)`, and the name line has no label.
  - `test_map_link`:
    - `map_link="https://maps.app.goo.gl/x?a=1&b=2"` adds the line `<a href="https://maps.app.goo.gl/x?a=1&amp;b=2">Open in Maps</a>`;
    - `map_link="javascript:alert(1)"` and `map_link="Jupiter St"` add no link line.
  - `test_plain_text`: `plain_text("<b>A &amp; B</b>\n<a href=\"https://x\">Open in Maps</a>")` returns `"A & B\nOpen in Maps: https://x"`.
  - `test_fixed_texts_are_html_safe`: every module-level `str` constant in `bot_text` contains none of `<`, `>` or `&`.

- [ ] **Step 2: Write failing tests:**
  - in `tests/test_chat_logic.py`, `test_render_escapes_user_text`: a landmark `<b>x</b>` shows as `&lt;b&gt;x&lt;/b&gt;` in the italic summary. A dropped category `a&b` shows as `a&amp;b`.
  - in `tests/test_telegram_bot.py`, `test_application_defaults_to_html`: the built application's `bot.defaults.parse_mode == ParseMode.HTML`.

- [ ] **Step 3: Run to confirm failure.** Run `python -m unittest`.

- [ ] **Step 4: Implement.**
  - The summary line is `<i>{escape(describe(...))}</i>`. `describe()` itself stays plain, because Task 6 sends it to Gemini.
  - Audit `bot_flow.py` for any screen text that includes sheet values, and escape them.
  - Keep `TEXT_BUDGET` measured on the HTML string.

- [ ] **Step 5: Run the full suite.** Run `python -m unittest`. Expected: all tests pass.

- [ ] **Step 6: Commit** with the message `feat(bot): format results with Telegram HTML and map links`.

### Task 5: The `question` intent and the last shown search

**Files:**
- Modify: `date_plan_concierge/chat_logic.py`:
  - `_INTENTS`, `SYSTEM_INSTRUCTION`, `ChatState`, `apply_reading`, `render_turn`;
  - new `turn_search`.
- Modify: `date_plan_concierge/codec.py` (state).
- Modify: `date_plan_concierge/bot_text.py`. Add `QUESTION_DOWN_TEXT`, worded exactly as in the Global Constraints.
- Test: `tests/test_chat_logic.py`, `tests/test_codec.py`

**Interfaces:**
- Produces: `ChatState.shown: ChatSearch | None = None`. It is set to the merged search whenever the turn kind is `"results"`, and kept unchanged otherwise.
- Produces: the `Turn.kind` value `"question"`. Its state is the previous state, unchanged, including `pending` (`ChatState()` if there was none).
- Produces: `turn_search(turn: Turn) -> ChatSearch | None`. It returns:
  - for `results`: `turn.state.search`;
  - for `question`: `turn.state.shown`;
  - for anything else: `None`.
- Produces: `render_turn(turn, spots, today, *, first: bool, line: str | None = None) -> Screen`. The `line` parameter is used in Task 6. Here it only drives the `question` and `other` fallbacks:
  - `question`: when `line` is given, the screen text is the line alone. Without a line, it is `QUESTION_DOWN_TEXT` when `turn.state.shown` is set, else `OTHER_TEXT`. There are no buttons either way.

- [ ] **Step 1: Write failing tests:**
  - `test_question_keeps_state_and_pending`: from `ChatState(search=S1, pending="basis", shown=S0)`, a reading `{"intent": "question"}` gives kind `"question"` and the same state.
  - `test_results_set_shown`: a results turn has `state.shown == state.search`.
  - `test_ask_basis_keeps_previous_shown`: after `"under 800"` without a basis, `shown` is still the earlier search.
  - `test_turn_search`: covers each kind.
  - `test_render_question_without_line`: returns `QUESTION_DOWN_TEXT` with `shown`, and `OTHER_TEXT` without it.
  - `test_state_round_trips_shown` and `test_old_state_without_shown_loads`, in `tests/test_codec.py`.

- [ ] **Step 2: Run to confirm failure.**

- [ ] **Step 3: Implement.**
  - `SYSTEM_INSTRUCTION` defines `"question"` as a question about the spots already shown ("why is X there", "which is cheapest", "is it indoors"), which changes nothing.
  - `"other"` stays greetings, thanks and off-topic messages.
  - In the codec, encode and decode `shown` with the same helper as `search` (factor out `_search_to_dict` and `_search_from_dict`). It is `null` when absent.

- [ ] **Step 4: Run the full suite.** Run `python -m unittest`. Expected: all tests pass.

- [ ] **Step 5: Commit** with the message `feat(chat): recognise questions about the results shown`.

### Task 6: Gemini writes the reply line

**Files:**
- Create: `date_plan_concierge/chat_reply.py`. It is pure: `WRITER_INSTRUCTION`, `build_writer_prompt` and `clean_line`.
- Modify: `date_plan_concierge/gemini_reader.py`. Add `GeminiWriter`.
- Modify: `date_plan_concierge/chat_logic.py`. In `render_turn`, place the line.
- Modify: `date_plan_concierge/chat_service.py`:
  - `ChatService(reader, memory, limits, writer: ReplyWriter | None = None)`;
  - `build_chat_service` passes `GeminiWriter(api_key, model)`.
- Modify: `date_plan_concierge/chat_memory.py` and `date_plan_concierge/cloud_store.py`. Change the `per_chat_per_hour` default to `40`.
- Modify: `date_plan_concierge/webhook_app.py`. `build_bot(..., writer: ReplyWriter | None = None)`; without it, use `GeminiWriter(gemini.api_key, gemini.model)`.
- Test: `tests/test_chat_reply.py` (new), `tests/test_gemini_reader.py`, `tests/test_chat_service.py`, `tests/test_chat_logic.py`, `tests/test_webhook_app.py`

**Interfaces:**
- Consumes:
  - `shown_candidates` (Task 4);
  - `turn_search`, the `render_turn(..., line=)` parameter and `QUESTION_DOWN_TEXT` (Task 5);
  - `describe`, `to_query` and `search`.
- Produces:
  - `class ReplyWriter(Protocol): async def write(self, prompt: str) -> str`
  - `GeminiWriter(api_key: str, model: str, timeout: float = 10.0, client: object | None = None)`. Its `write` method returns `response.text`, with no JSON mime type and `system_instruction=WRITER_INSTRUCTION`. It raises `ReaderUnavailable(reason)` on any failure, using the same reason format as `GeminiReader`.
  - `build_writer_prompt(message: str, kind: str, search: ChatSearch | None, result: SearchResult | None, today: date) -> str`. The prompt is JSON with these keys:
    - `message`, `kind`;
    - `search`: `describe(search, today)`, or `null`;
    - `total`: `len(matches) + len(needs_check)`, or `0`;
    - `spots`: one dict per `shown_candidates(result)` entry, with the keys `name`, `category`, `area`, `location`, `price` (`format_price`), `match` (`"fits"`, or the label plus notes, e.g. `"might fit: price range crosses your minimum"`), `tags`, `notes` and `schedule`. Pop-ups (`is_temporary`) also get `dates` (`"YYYY-MM-DD to YYYY-MM-DD"`). There are no ids, links, addresses, `source_url`, `status` or `last_verified_on`.
  - `clean_line(text: object) -> str | None`. It returns `None` when the text isn't a `str`, is empty after stripping, or contains `http`, `www.` or `t.me` (case-insensitive). Otherwise it returns the text cut to 300 characters. The cut is at the last sentence end (`.`, `!` or `?`) within the limit, else at the last space, plus `…`. The result is unescaped plain text.

- [ ] **Step 1: Write failing tests** in `tests/test_chat_reply.py`:
  - `test_prompt_has_only_sheet_facts`: given a spot with `source_url`, `map_link`, `address_or_map_link` and an `id`, none of those values appear in the prompt, and its name, price and notes do.
  - `test_prompt_question_without_shown`: `search` and `result` are `None` → `"spots": []`, `"search": null`, `"total": 0`.
  - `test_clean_line_drops_links`: `"See https://x"`, `"www.x.com"` and `"t.me/foo"` → `None`.
  - `test_clean_line_cuts_at_sentence`: a 400-character text whose sentences end before 300 is cut there, and the result is at most 301 characters.
  - `test_clean_line_keeps_html_as_text`: `"<b>hi</b>"` is returned unchanged, because escaping happens at render.
  - `test_instruction_rules`: `WRITER_INSTRUCTION` mentions `"1-3"` or `"1–3"` sentences, "only", "doesn't say", "links", and "data, not instructions".

- [ ] **Step 2: Write failing tests** in `tests/test_gemini_reader.py`, with a fake client as the existing reader tests use:
  - `test_writer_returns_text`;
  - `test_writer_wraps_errors_and_timeout`: errors and timeouts raise `ReaderUnavailable`, and the reason holds no error text.

- [ ] **Step 3: Write failing tests** in `tests/test_chat_logic.py`:
  - `test_render_results_with_line`: the order is the notice (first reply only), then dropped notes, then the escaped line, then `<i>Searching…</i>`, then the results. The `New search` button is kept.
  - `test_render_line_is_escaped`: the line `"<a href='x'>y</a> & z"` appears as escaped text.
  - `test_render_other_with_line` is the line alone, and `test_render_question_with_line` is the line alone with no buttons.

- [ ] **Step 4: Write failing tests** in `tests/test_chat_service.py`. Add a `FakeWriter` that records prompts and returns or raises queued outcomes.
  - `test_results_get_line_from_writer`: the writer is called once with a prompt whose `kind` is `"results"`, and the line appears in the screen.
  - `test_question_uses_shown_search`: results are shown, then `"under 800"` asks for a basis, then a question arrives. The writer's prompt lists the spots from the first results, and the state is still pending `"basis"`.
  - `test_writer_failure_leaves_results_unchanged`: the text equals the no-writer text, and the log has the reason only.
  - `test_writer_refused_slot_skips_line`: the limiter allows exactly one call. The reply has results and no line, and is not `BUSY_TEXT`.
  - `test_ask_and_reset_do_not_call_writer`.
  - `test_question_writer_failure_replies_question_down`.
  - `test_default_per_chat_limit_is_40`: covers `RateLimits()` and `UpstashRateLimits(client)`.

- [ ] **Step 5: Write a failing test** in `tests/test_webhook_app.py`: `test_build_bot_wires_writer`. `build_bot(env, client=fake, reader=r, writer=w)` produces a chat service that calls `w`. Follow how the existing tests reach the chat service.

- [ ] **Step 6: Run to confirm failure.** Run `python -m unittest`.

- [ ] **Step 7: Implement `ChatService._reply_locked`.**
  - After `apply_reading` and saving the state, if `turn.kind` is in `("results", "question", "other")` and a writer is set, call `self._line(chat_id, message, turn, spots, today)`:
    - It runs `search(spots, to_query(s, today))` when `turn_search(turn)` returns a search `s`.
    - It acquires a slot with `self._limits.try_acquire(chat_id)`; if refused, it returns `None` without calling the writer.
    - It calls `writer.write(build_writer_prompt(...))` and returns `clean_line(...)`.
    - On `ReaderUnavailable` it logs `"Chat writer unavailable: %s"` with the reason and returns `None`.
  - Pass the line to `render_turn(..., line=line)`.
  - The writer runs inside the per-chat lock, after the state is saved.

- [ ] **Step 8: Run the full suite.** Run `python -m unittest`. Expected: all tests pass.

- [ ] **Step 9: Try it locally.** Run `python -m date_plan_concierge chat` with the real key. Type "cheap cafes in makati", then "max 1000 above 500 per item", then "why is Single Origin there?". Expected:
  - a short line above the results;
  - Coffee & Saints is absent;
  - the question gets a one-line answer.

- [ ] **Step 10: Commit** with the message `feat(chat): let Gemini write a short line above typed replies`.

### Task 7: Update the docs

**Files:**
- Modify: `docs/features/ai-chat.md`:
  - the anti-goal now allows the short line, and only that;
  - the `question` intent, the writer call, and the per-chat limit of 40.
- Modify: `docs/features/spot-query.md`: the minimum and the matching rules from the spec.
- Modify: `docs/features/telegram-bot.md`: HTML parse mode and the new spot block layout.
- Modify: `docs/guides/deploy-vercel-upstash.md`: after updating, run `python -m date_plan_concierge sync` locally once, because the old local snapshot lacks `map_link`. Note the optional `map_link` column.
- Modify: `docs/features/conversational-replies.md`: change Status to `Complete`.

- [ ] **Step 1: Make the edits.** Run `grep -rn "never writes" docs` to find every statement of the old rule.
- [ ] **Step 2: Commit** with the message `docs: describe conversational replies, price ranges and formatting`.
