# AI Chat Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Typed, back-and-forth requests to the Telegram bot. Gemini (free tier) reads each message into structured changes, and the bot's own code merges them into a per-chat search, runs `search()`, and replies from fixed templates.

**Architecture:**
- `chat_logic.py` (pure) does all of the following:
  - defines the model's JSON schema and validates its output into a `Reading`;
  - merges a `Reading` into the chat's `ChatSearch`;
  - decides the reply kind;
  - renders the reply `Screen`;
  - builds the prompt.
- `chat_memory.py` keeps per-chat state and the rate limits in memory.
- `gemini_reader.py` is the only module that talks to Google.
- `chat_service.py` ties these together for one message.
- `telegram_bot.py` and `cli.py` wire it in. A `chat` CLI command lets the owner try typed requests in the terminal.

**Tech Stack:**
- Python
- `google-genai` (Google Gen AI SDK, v3), using `client.aio.models.generate_content` with JSON-schema output
- `python-telegram-bot`
- `unittest`

**Spec:** `docs/features/ai-chat.md` (builds on `docs/features/telegram-bot.md` and `docs/features/spot-query.md`)

## Global Constraints

- The only new runtime dependency is `google-genai>=3.9,<4`. If its metadata requires a newer Python than `>=3.10`, raise `requires-python` in `pyproject.toml` to match (Task 4).
- `chat_logic.py`, `chat_memory.py`, `bot_text.py` and `bot_flow.py` import nothing from `telegram` or `google`. They do no network, file or print I/O. Clocks are injected.
- The model never writes text that users see. Every bot sentence comes from a `bot_text` constant, from `describe()` or from `format_results()`.
- Message text, the Gemini key and the Telegram token are never logged. Prompts carry no chat ID, name or other user data.
- Tests never call Google or Telegram.
- Settings, read from the environment or `.env`:
  - `GEMINI_API_KEY`;
  - `GEMINI_MODEL`, default `gemini-3.5-flash-lite`;
  - `GEMINI_MAX_PER_MINUTE`, default `10`;
  - `GEMINI_MAX_PER_DAY`, default `200`.

  The per-chat limit is fixed at 20 per hour. Memory expires after 1,800 seconds, and a Gemini call times out after 15 seconds.
- Plain-text messages only; never set `parse_mode`.
- Work happens on branch `feat/ai-chat`, which the controller creates with the spec and this plan committed.
- Commit messages follow the repo's conventional style and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A category, area or tag the sheet doesn't have, or malformed or injected model output, must be dropped with a note or answered with the "can't read typed messages" reply, never crash or filter wrongly. → Task 1 `test_parse_reading_rejects_invalid_shapes`, Task 2 `test_unknown_values_are_dropped_with_notes`, Task 5 `test_invalid_reading_replies_ai_down`.
2. A follow-up must change only what it names: "what about Makati" keeps the category and budget, and "under 200" keeps the basis. → Task 2 `test_follow_up_changes_only_named_fields`, `test_new_amount_keeps_previous_basis_and_comparison_sets_inclusive`.
3. Every Gemini failure must become the same short reply, with no key or message text in errors or logs: a timeout, an exception whose text contains the key, non-JSON output, or a non-object. → Task 4 `test_failures_become_reader_unavailable_without_details`, Task 5 `test_reader_failure_replies_ai_down_keeps_state_and_logs_without_text`.
4. Many chats together must hit the whole-bot limits and get the busy reply while buttons keep working. Failed calls count, refused ones don't. → Task 3 limit tests, Task 5 `test_limits_reply_busy_without_calling_reader`.
5. After memory expires, or after `/find` or `New search`, the next typed message must start fresh and show the notice again. → Task 3 `test_memory_expires_after_ttl`, Task 5 `test_forget_clears_memory_so_notice_shows_again`, Task 6 handler tests.

---

### Task 1: Readings, chat search and summary (`chat_logic.py`, part 1)

**Files:**
- Create: `date_plan_concierge/chat_logic.py`
- Create: `tests/test_chat_logic.py`

**Interfaces:**
- Consumes: `search.SpotQuery`; `matching.is_active`, `matching.normalize`, `matching.next_weekend`; `tests.factories.make_spot`.
- Produces:
  - `BASES = ("per person", "per item", "per group")`
  - `ChatSearch(category: str | None = None, area: str | None = None, landmark: str | None = None, tags: frozenset[str] = frozenset(), popups: bool = False, dates: tuple[date, ...] | None = None, budget: Decimal | None = None, basis: str | None = None, inclusive: bool = True)`. It is frozen. `dates=None` means today.
  - `ChatState(search: ChatSearch = ChatSearch(), pending: str | None = None)`. It is frozen. `pending` is `"basis"` or `"amount"`.
  - `SheetOptions(categories: tuple[str, ...], areas: tuple[str, ...], tags: tuple[str, ...])`. It is frozen.
  - `sheet_options(spots: Sequence[Spot]) -> SheetOptions`. It covers active spots only, in first-seen order, deduplicated by `normalize()` and keeping the first label. Tags come from splitting `spot.tags` on commas, stripped, with blanks dropped. Areas skip blanks.
  - `Reading(intent: str, category: str | None = None, area: str | None = None, landmark: str | None = None, tags: tuple[str, ...] = (), tags_mode: str = "add", clear: frozenset[str] = frozenset(), amount: Decimal | None = None, basis: str | None = None, comparison: str | None = None, budget_word: bool = False, when: str | None = None, on_date: date | None = None, popups: bool | None = None)`. It is frozen. The field is `on_date`, not `date`, so it doesn't shadow the `date` type in the class body.
  - `READING_SCHEMA: dict`, a JSON Schema object whose `properties` are exactly `Reading`'s fields and whose `required` is `["intent"]`. It uses `enum` for:
    - `intent`: `search`, `reset`, `other`;
    - `tags_mode`: `add`, `replace`;
    - `clear` items: `category`, `area`, `landmark`, `tags`, `budget`, `dates`;
    - `basis`: `BASES`;
    - `comparison`: `under`, `up_to`;
    - `when`: `today`, `weekend`, `date`.

    `on_date` is a `YYYY-MM-DD` string.
  - `parse_reading(data: object) -> Reading`. It raises `ValueError` on any invalid shape. `None` or a blank string counts as absent. `amount` must be a non-negative `int`, `float` or numeric string (never a `bool`) and is converted with `Decimal(str(x))`. `when == "date"` requires a valid `on_date`.
  - `to_query(search: ChatSearch, today: date) -> SpotQuery`. An unset category gives `categories=None` and empty tags give `tags_any=None`. `dates=None` becomes `(today,)`. It is only called when the reply kind is `results`, so a budget always has a basis. (`SpotQuery` raises when it gets a budget without a basis.)
  - `describe(search: ChatSearch, today: date) -> str`
  - `budget_phrase(search: ChatSearch) -> str`, for example `"up to PHP 300 per person"` or `"under PHP 1,500 per item"`. The amount is formatted with `f"{amount:,.0f}"`. With no basis yet, the basis is left out (`"up to PHP 300"`).

`describe` format: `"Searching: "` followed by the parts joined with `" · "`, in this order:
1. the category, if set;
2. `"pop-ups"`, if `popups` is set;
3. `"anything"`, if neither of the above;
4. the area;
5. `f"near {landmark}"`;
6. `budget_phrase`, if a budget is set;
7. `"tagged " + ", ".join(sorted(tags))`;
8. the dates: nothing when `None` or `(today,)`; `"this weekend"` when they equal `next_weekend(today)`; `f"on {d:%a} {d.day} {d:%b}"` for a single other date.

- [ ] **Step 1: Write the failing tests in `tests/test_chat_logic.py`**

Fixtures: `TODAY = date(2026, 12, 10)` (Thursday), `SAT = date(2026, 12, 12)`, `SUN = date(2026, 12, 13)`.

```python
SPOTS = [
    make_spot(id="C1", name="Kape Co", category="Cafe", area="BGC", tags="coffee, vinyl"),
    make_spot(id="C2", name="Brew", category="Cafe", area="Makati", tags="Vinyl"),
    make_spot(id="G1", name="Gifts", category="Gift Shop", area="Makati", tags=""),
    make_spot(id="X1", category="Activity", area="Manila", status="Closed", tags="karaoke"),
]

def test_sheet_options_lists_active_values_in_first_seen_order(self):
    self.assertEqual(sheet_options(SPOTS), SheetOptions(("Cafe", "Gift Shop"), ("BGC", "Makati"), ("coffee", "vinyl")))

def test_reading_schema_lists_every_reading_field(self):
    self.assertEqual(set(READING_SCHEMA["properties"]), {f.name for f in dataclasses.fields(Reading)})
    self.assertEqual(READING_SCHEMA["required"], ["intent"])

def test_parse_reading_fills_defaults(self):
    self.assertEqual(parse_reading({"intent": "other"}), Reading(intent="other"))

def test_parse_reading_reads_every_field(self):
    data = {"intent": "search", "category": "Cafe", "area": "BGC", "landmark": "Rockwell", "tags": ["vinyl"],
            "tags_mode": "replace", "clear": ["budget"], "amount": 300, "basis": "per person",
            "comparison": "under", "budget_word": False, "when": "date", "on_date": "2026-12-20", "popups": True}
    self.assertEqual(parse_reading(data), Reading(
        intent="search", category="Cafe", area="BGC", landmark="Rockwell", tags=("vinyl",), tags_mode="replace",
        clear=frozenset({"budget"}), amount=Decimal("300"), basis="per person", comparison="under",
        budget_word=False, when="date", on_date=date(2026, 12, 20), popups=True))

def test_parse_reading_treats_null_and_blank_as_absent(self):
    self.assertEqual(parse_reading({"intent": "search", "category": None, "area": "  ", "tags": None}), Reading(intent="search"))

def test_parse_reading_rejects_invalid_shapes(self):
    for data in ({}, {"intent": "dance"}, {"intent": "search", "amount": -5}, {"intent": "search", "amount": "lots"},
                 {"intent": "search", "amount": True}, {"intent": "search", "basis": "per hour"},
                 {"intent": "search", "tags": "vinyl"}, {"intent": "search", "clear": ["everything"]},
                 {"intent": "search", "when": "date"}, {"intent": "search", "when": "date", "on_date": "next friday"},
                 {"intent": "search", "popups": "yes"}, ["not", "a", "dict"], None):
        with self.subTest(data=data):
            with self.assertRaises(ValueError):
                parse_reading(data)

def test_to_query_defaults_to_today(self):
    self.assertEqual(to_query(ChatSearch(), TODAY), SpotQuery(dates=(TODAY,)))

def test_to_query_maps_every_field(self):
    chat_search = ChatSearch(category="Cafe", area="BGC", landmark="Rockwell", tags=frozenset({"vinyl"}), popups=True,
                             dates=(SAT, SUN), budget=Decimal("300"), basis="per person", inclusive=False)
    self.assertEqual(to_query(chat_search, TODAY), SpotQuery(
        categories=frozenset({"Cafe"}), area="BGC", landmark="Rockwell", tags_any=frozenset({"vinyl"}),
        budget=Decimal("300"), basis="per person", budget_inclusive=False, dates=(SAT, SUN), popups_only=True))

def test_describe(self):
    self.assertEqual(describe(ChatSearch(), TODAY), "Searching: anything")
    self.assertEqual(describe(ChatSearch(category="Cafe", area="Makati", tags=frozenset({"vinyl", "coffee"}),
                                         budget=Decimal("300"), basis="per person"), TODAY),
                     "Searching: Cafe · Makati · up to PHP 300 per person · tagged coffee, vinyl")
    self.assertEqual(describe(ChatSearch(popups=True, landmark="Rockwell", dates=(SAT, SUN), budget=Decimal("1500"),
                                         basis="per item", inclusive=False), TODAY),
                     "Searching: pop-ups · near Rockwell · under PHP 1,500 per item · this weekend")
    self.assertEqual(describe(ChatSearch(dates=(date(2026, 12, 20),)), TODAY), "Searching: anything · on Sun 20 Dec")
    self.assertEqual(describe(ChatSearch(dates=(TODAY,)), TODAY), "Searching: anything")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_chat_logic -v`
Expected: ERROR, `ModuleNotFoundError` for `date_plan_concierge.chat_logic`.

- [ ] **Step 3: Implement the interfaces above in `date_plan_concierge/chat_logic.py`**

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: OK, with 9 more tests than before this task.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/chat_logic.py tests/test_chat_logic.py
git commit -m "feat(chat): add model reading schema, chat search and summary"
```

---

### Task 2: Merging, replies and prompt (`chat_logic.py`, part 2; `bot_text.py`)

**Files:**
- Modify: `date_plan_concierge/chat_logic.py`
- Modify: `date_plan_concierge/bot_text.py`
- Modify: `tests/test_chat_logic.py`, `tests/test_bot_text.py`

**Interfaces:**
- Consumes: Task 1's types; `bot_flow.Screen`, `bot_flow.Button`, `bot_flow.NEW_SEARCH`; `bot_text.format_results`; `search.search`.
- Produces, in `bot_text.py`:
  - `NOTICE_TEXT = "Note: typed messages are read by Google's Gemini, which may use them to improve its products and may have them reviewed by people. Please don't type anything personal. This bot is for adults (18+)."`
  - `ASK_BASIS_TEXT = "Is that per person, per item or per group?"`
  - `ASK_AMOUNT_TEXT = "Under how much?"`
  - `RESET_TEXT = "Okay, starting fresh. What are you looking for?"`
  - `OTHER_TEXT = 'I can search the spot list for you. Try "cheap cafe in BGC", "gifts near Rockwell" or "pop-ups this weekend", or tap /find.'`
  - `BUSY_TEXT = "Lots of people are typing right now, so I can't read typed messages for a bit. Tap /find to search with buttons."`
  - `AI_DOWN_TEXT = "I can't read typed messages right now. Tap /find to search with buttons."`
  - `HELP_TEXT` is updated to say you can also type requests, with one example, and to include the substance of `NOTICE_TEXT`: Gemini, Google's data use, nothing personal, 18+.
- Produces, in `chat_logic.py`:
  - `Turn(state: ChatState | None, kind: str, dropped: tuple[str, ...])`. It is frozen. `kind` is one of `"results"`, `"ask_basis"`, `"ask_amount"`, `"reset"` or `"other"`. A `state` of `None` means the memory is cleared.
  - `apply_reading(state: ChatState | None, reading: Reading, options: SheetOptions, today: date) -> Turn`
  - `render_turn(turn: Turn, spots: Sequence[Spot], today: date, *, first: bool) -> Screen`
  - `SYSTEM_INSTRUCTION: str`. It tells the model to return only the schema's JSON and explains each field. Changes are relative to the current search: fields not mentioned stay absent, `clear` empties a field, and `tags_mode` decides between adding and replacing. A new full request names what it replaces. Values should come from the given lists. A number goes in `amount`; "under" means `comparison: "under"`; "up to"/"max"/"budget of" means `up_to`; a budget word with no number sets `budget_word`. Anything that isn't a spot request is `intent: "other"`, and "start over" or "never mind" is `reset`. The wording is the builder's.
  - `build_prompt(message: str, state: ChatState | None, options: SheetOptions, today: date) -> str`. It returns `json.dumps` of exactly these keys:
    - `message`;
    - `today` (`f"{today.isoformat()} ({today:%A})"`);
    - `current_search`: `ChatSearch`'s fields, with dates as ISO strings, `budget` as a string, tags sorted, and `None` kept;
    - `pending_question`;
    - `categories`, `areas`, `tags`: lists from `options`.

Rules for `apply_reading`:
- `reset` gives `Turn(None, "reset", ())`.
- `other` keeps the state, giving `Turn(state or ChatState(), "other", ())`.
- `search` starts from `state.search`, or an empty search when there's no state, then:
  1. Applies `clear`. Clearing `budget` also resets `basis` and `inclusive`. Clearing `dates` sets them to `None`.
  2. Sets `category`, `area` and each tag to the matching sheet label from `options` (compared with `normalize()`). An unmatched value is dropped, with the note `'The sheet has no category "X".'`, `'The sheet has no area "X".'` or `'No spot in the sheet is tagged "X".'`, in that order.
  3. Sets `landmark` to the stripped text.
  4. Merges tags by `tags_mode`.
  5. Sets `popups` when it isn't `None`.
  6. Sets dates from `when`: `today` gives `(today,)`, `weekend` gives `next_weekend(today)`, and `date` gives `(on_date,)` only if `today <= on_date <= today + 60 days`. Outside that range, the note is `"I can only check dates in the next 60 days."` and the dates are left unchanged.
  7. An `amount` sets `budget`, with `inclusive = comparison != "under"`. The basis stays as before unless the reading has one; a `basis` on its own sets just the basis.
  8. Then the reply kind:
     - `budget_word` with no `amount` gives `ask_amount`, with pending `"amount"`;
     - otherwise, a budget without a basis gives `ask_basis`, with pending `"basis"`;
     - otherwise `results`, with pending `None`.

`render_turn` text, with parts joined by blank lines (`"\n\n"`):
1. `NOTICE_TEXT`, if `first`;
2. each dropped note;
3. then the body:
   - `results`: `describe(...)` followed by `format_results(search(spots, to_query(...)))`, with buttons `((Button("New search", NEW_SEARCH),),)`;
   - `ask_basis`: `ASK_BASIS_TEXT`;
   - `ask_amount`: `ASK_AMOUNT_TEXT`, plus `f" Right now it's {budget_phrase(...)}."` when a budget is set;
   - `reset`: `RESET_TEXT`;
   - `other`: `OTHER_TEXT`.

Every kind except `results` has no buttons.

- [ ] **Step 1: Write the failing tests**

In `tests/test_chat_logic.py`, with `OPTIONS = sheet_options(SPOTS)` and `def read(**fields): return Reading(intent="search", **fields)`:

```python
def test_first_request_sets_sheet_labels_and_shows_results(self):
    turn = apply_reading(None, read(category="cafe", area="bgc", landmark=" Rockwell Center "), OPTIONS, TODAY)
    self.assertEqual(turn, Turn(ChatState(ChatSearch(category="Cafe", area="BGC", landmark="Rockwell Center")), "results", ()))

def test_follow_up_changes_only_named_fields(self):
    state = ChatState(ChatSearch(category="Cafe", area="BGC", budget=Decimal("300"), basis="per person"))
    turn = apply_reading(state, read(area="Makati"), OPTIONS, TODAY)
    self.assertEqual(turn.state.search, ChatSearch(category="Cafe", area="Makati", budget=Decimal("300"), basis="per person"))

def test_new_amount_keeps_previous_basis_and_comparison_sets_inclusive(self):
    state = ChatState(ChatSearch(budget=Decimal("300"), basis="per person"))
    turn = apply_reading(state, read(amount=Decimal("200"), comparison="under"), OPTIONS, TODAY)
    self.assertEqual((turn.kind, turn.state.search), ("results", ChatSearch(budget=Decimal("200"), basis="per person", inclusive=False)))

def test_amount_without_basis_asks_for_basis_then_answer_completes(self):
    asked = apply_reading(None, read(category="Cafe", amount=Decimal("300")), OPTIONS, TODAY)
    self.assertEqual((asked.kind, asked.state.pending), ("ask_basis", "basis"))
    done = apply_reading(asked.state, read(basis="per person"), OPTIONS, TODAY)
    self.assertEqual(done, Turn(ChatState(ChatSearch(category="Cafe", budget=Decimal("300"), basis="per person")), "results", ()))

def test_budget_word_without_amount_asks_for_amount(self):
    state = ChatState(ChatSearch(category="Cafe", budget=Decimal("300"), basis="per person"))
    turn = apply_reading(state, read(budget_word=True), OPTIONS, TODAY)
    self.assertEqual((turn.kind, turn.state.pending, turn.state.search.budget), ("ask_amount", "amount", Decimal("300")))

def test_clear_and_tag_modes(self):
    state = ChatState(ChatSearch(area="BGC", tags=frozenset({"coffee"}), budget=Decimal("300"), basis="per item", inclusive=False))
    self.assertEqual(apply_reading(state, read(tags=("vinyl",)), OPTIONS, TODAY).state.search.tags, frozenset({"coffee", "vinyl"}))
    self.assertEqual(apply_reading(state, read(tags=("Vinyl",), tags_mode="replace"), OPTIONS, TODAY).state.search.tags, frozenset({"vinyl"}))
    cleared = apply_reading(state, read(clear=frozenset({"area", "tags", "budget"})), OPTIONS, TODAY)
    self.assertEqual(cleared.state.search, ChatSearch())

def test_unknown_values_are_dropped_with_notes(self):
    turn = apply_reading(None, read(category="Bar", area="Cebu", tags=("romantic", "vinyl")), OPTIONS, TODAY)
    self.assertEqual(turn.state.search, ChatSearch(tags=frozenset({"vinyl"})))
    self.assertEqual(turn.dropped, ('The sheet has no category "Bar".', 'The sheet has no area "Cebu".', 'No spot in the sheet is tagged "romantic".'))

def test_dates(self):
    weekend = apply_reading(None, read(when="weekend", popups=True), OPTIONS, TODAY)
    self.assertEqual(weekend.state.search, ChatSearch(popups=True, dates=(SAT, SUN)))
    self.assertEqual(apply_reading(weekend.state, read(when="today"), OPTIONS, TODAY).state.search.dates, (TODAY,))
    for day in (TODAY + timedelta(days=61), TODAY - timedelta(days=1)):
        with self.subTest(day=day):
            turn = apply_reading(None, read(when="date", on_date=day), OPTIONS, TODAY)
            self.assertEqual((turn.state.search.dates, turn.dropped), (None, ("I can only check dates in the next 60 days.",)))

def test_reset_and_other(self):
    state = ChatState(ChatSearch(category="Cafe"))
    self.assertEqual(apply_reading(state, Reading(intent="reset"), OPTIONS, TODAY), Turn(None, "reset", ()))
    self.assertEqual(apply_reading(state, Reading(intent="other"), OPTIONS, TODAY), Turn(state, "other", ()))
    self.assertEqual(apply_reading(None, Reading(intent="other"), OPTIONS, TODAY), Turn(ChatState(), "other", ()))

def test_render_results_with_notice_notes_and_summary(self):
    turn = Turn(ChatState(ChatSearch(category="Cafe", area="BGC")), "results", ('The sheet has no area "Cebu".',))
    expected = format_results(search(SPOTS, SpotQuery(categories=frozenset({"Cafe"}), area="BGC", dates=(TODAY,))))
    self.assertEqual(render_turn(turn, SPOTS, TODAY, first=True), Screen(
        "\n\n".join((NOTICE_TEXT, 'The sheet has no area "Cebu".', "Searching: Cafe · BGC", expected)),
        ((Button("New search", NEW_SEARCH),),)))

def test_render_other_kinds_without_notice(self):
    budgeted = ChatState(ChatSearch(budget=Decimal("300"), basis="per person"), pending="amount")
    cases = [
        (Turn(budgeted, "ask_amount", ()), "Under how much? Right now it's up to PHP 300 per person."),
        (Turn(ChatState(ChatSearch(budget=Decimal("300")), pending="amount"), "ask_amount", ()), "Under how much? Right now it's up to PHP 300."),
        (Turn(ChatState(pending="amount"), "ask_amount", ()), ASK_AMOUNT_TEXT),
        (Turn(ChatState(pending="basis"), "ask_basis", ()), ASK_BASIS_TEXT),
        (Turn(None, "reset", ()), RESET_TEXT),
        (Turn(ChatState(), "other", ()), OTHER_TEXT),
    ]
    for turn, text in cases:
        with self.subTest(kind=turn.kind, text=text):
            self.assertEqual(render_turn(turn, SPOTS, TODAY, first=False), Screen(text, ()))

def test_build_prompt_carries_context_but_no_user_identity(self):
    state = ChatState(ChatSearch(category="Cafe", budget=Decimal("300"), basis="per person"), pending="basis")
    data = json.loads(build_prompt("what about Makati", state, OPTIONS, TODAY))
    self.assertEqual(set(data), {"message", "today", "current_search", "pending_question", "categories", "areas", "tags"})
    self.assertEqual((data["message"], data["today"], data["pending_question"]), ("what about Makati", "2026-12-10 (Thursday)", "basis"))
    self.assertEqual((data["current_search"]["category"], data["current_search"]["budget"]), ("Cafe", "300"))
    self.assertEqual((data["categories"], data["areas"], data["tags"]), (["Cafe", "Gift Shop"], ["BGC", "Makati"], ["coffee", "vinyl"]))
```

In `tests/test_bot_text.py`, add `test_help_mentions_typing_gemini_and_adults`: `HELP_TEXT` contains `"Gemini"`, `"18"` and `"/find"`, and `OTHER_TEXT` contains `"/find"`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_chat_logic tests.test_bot_text -v`
Expected: ImportError on the new names.

- [ ] **Step 3: Implement** the interfaces and rules above.

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: OK, with 13 more tests than before this task.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/chat_logic.py date_plan_concierge/bot_text.py tests/test_chat_logic.py tests/test_bot_text.py
git commit -m "feat(chat): merge readings into a chat search and render replies"
```

---

### Task 3: Chat memory and limits (`chat_memory.py`)

**Files:**
- Create: `date_plan_concierge/chat_memory.py`
- Create: `tests/test_chat_memory.py`

**Interfaces:**
- Consumes: `chat_logic.ChatState`.
- Produces:
  - `ChatMemory(ttl_seconds: float = 1800, clock: Callable[[], float] = time.monotonic)`:
    - `get(chat_id: int) -> ChatState | None`: an entry expires once `clock() - stored_at >= ttl_seconds`, and `get` doesn't refresh it;
    - `put(chat_id: int, state: ChatState) -> None`: also purges expired entries;
    - `clear(chat_id: int) -> None`;
    - `__len__`.
  - `RateLimits(per_chat_per_hour: int = 20, per_minute: int = 10, per_day: int = 200, clock: Callable[[], float] = time.monotonic, today_fn: Callable[[], date] = ...)`:
    - `try_acquire(chat_id: int) -> bool` records the attempt only when it's allowed;
    - sliding windows of 3,600 s per chat and 60 s for the whole bot;
    - the daily count is keyed on `today_fn()`, and the CLI passes the Asia/Manila date. The default may be the local date.

- [ ] **Step 1: Write the failing tests in `tests/test_chat_memory.py`**

Use a small `Clock` class with a settable `now`, called as `clock()`.

- `test_memory_expires_after_ttl`:
  - `put(1, ChatState(pending="basis"))` at 0;
  - `get(1)` returns it at 1,799;
  - `get(1)` is `None` at 1,800.
- `test_clear_and_separate_chats`: two chats are independent, and `clear(1)` leaves chat 2.
- `test_expired_entries_are_purged_on_put`:
  - put chats 1 to 3 at 0;
  - put chat 4 at 1,800;
  - `len(memory) == 1`.
- `test_per_chat_limit`, with `per_chat_per_hour=2` and the other limits at 100:
  - chat 1 gets T, T, F, and chat 2 gets T;
  - at 3,600, chat 1 gets T again.
- `test_global_per_minute_limit`, with `per_minute=2`:
  - chats 1 and 2 get T, and chat 3 gets F;
  - at 60, chat 3 gets T.
- `test_global_per_day_limit_resets_on_new_day`, with `per_day=2` and a mutable `today_fn`:
  - two T, then F;
  - the next day, T.
- `test_refused_attempts_do_not_count`, with `per_minute=1`:
  - chat 1 gets T, then chat 2 gets F;
  - at 60, chat 2 gets T, then chat 3 gets F (only one call counted since 60).

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_chat_memory -v`
Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `date_plan_concierge/chat_memory.py`.**

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: OK, with 7 more tests than before this task.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/chat_memory.py tests/test_chat_memory.py
git commit -m "feat(chat): keep per-chat memory and rate limits in memory"
```

---

### Task 4: Gemini reader (`gemini_reader.py`)

**Files:**
- Modify: `pyproject.toml`
- Create: `date_plan_concierge/gemini_reader.py`
- Create: `tests/test_gemini_reader.py`

**Interfaces:**
- Consumes: `chat_logic.READING_SCHEMA`, `chat_logic.SYSTEM_INSTRUCTION`.
- Produces:
  - `ReaderUnavailable(Exception)`. Its message is only a short reason, such as the error's type name. It never carries the error text.
  - `MessageReader`, a `Protocol` with `async def read(self, prompt: str) -> dict`.
  - `GeminiReader(api_key: str, model: str, timeout: float = 15.0, client: object | None = None)`:
    - builds `genai.Client(api_key=api_key)` when `client` is `None`;
    - `read(prompt)` awaits `client.aio.models.generate_content(model=model, contents=prompt, config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, response_mime_type="application/json", response_json_schema=READING_SCHEMA))` inside `asyncio.wait_for(..., timeout)`;
    - returns `json.loads(response.text)`, which must be a `dict`;
    - any exception, a timeout, non-JSON output, or a non-`dict` raises `ReaderUnavailable(...) from None`.

- [ ] **Step 1: Add the dependency, install it, and check the SDK surface**

1. Add `"google-genai>=3.9,<4"` to `dependencies`.
2. Run `python -m pip install -e .`.
3. Run `python -c "import importlib.metadata as m; print(m.version('google-genai'), m.metadata('google-genai')['Requires-Python'])"`. If that requires more than Python 3.10, set `requires-python` to match.
4. Confirm the call shape without the network:
   `python -c "from google import genai; from google.genai import types; types.GenerateContentConfig(system_instruction='x', response_mime_type='application/json', response_json_schema={'type': 'object'}); c = genai.Client(api_key='test'); print(callable(c.aio.models.generate_content))"`
   Expected: `True`.

If any name differs in the installed SDK, stop and report NEEDS_CONTEXT with the error.

- [ ] **Step 2: Write the failing tests in `tests/test_gemini_reader.py`**

Use `IsolatedAsyncioTestCase`. The fake client is `SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(...))))`.

- `test_read_sends_model_prompt_and_schema_and_parses_json`:
  - the fake returns `SimpleNamespace(text='{"intent": "other"}')`;
  - `await GeminiReader("KEY", "gemini-test", client=fake).read("PROMPT")` equals `{"intent": "other"}`;
  - the call's kwargs have `model == "gemini-test"` and `contents == "PROMPT"`, and its `config` has `response_mime_type == "application/json"`, `response_json_schema == READING_SCHEMA` and `system_instruction == SYSTEM_INSTRUCTION`.
- `test_failures_become_reader_unavailable_without_details`: each of these raises `ReaderUnavailable`, and `"AIzaSECRET"` is not in `str(error)`:
  - side effect `Exception("bad key AIzaSECRET")`;
  - a fake that `await asyncio.sleep(1)`, with `timeout=0.01`;
  - text `"not json"`;
  - text `'["list"]'`;
  - text `None`.
- `test_builds_real_client_with_key`: with `patch("date_plan_concierge.gemini_reader.genai.Client")`, `GeminiReader("KEY", "m")` calls it once with `api_key="KEY"`.

- [ ] **Step 3: Run them to verify they fail**

Run: `python -m unittest tests.test_gemini_reader -v`
Expected: `ModuleNotFoundError`.

- [ ] **Step 4: Implement `date_plan_concierge/gemini_reader.py`.**

- [ ] **Step 5: Run the full suite**

Run: `python -m unittest`
Expected: OK, with 3 more tests than before this task, and no network access.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml date_plan_concierge/gemini_reader.py tests/test_gemini_reader.py
git commit -m "feat(chat): add Gemini reader with JSON-schema output"
```

---

### Task 5: Chat service (`chat_service.py`)

**Files:**
- Create: `date_plan_concierge/chat_service.py`
- Create: `tests/test_chat_service.py`

**Interfaces:**
- Consumes:
  - Tasks 1 and 2: `sheet_options`, `build_prompt`, `parse_reading`, `apply_reading`, `render_turn`, `ChatState`;
  - Task 3: `ChatMemory`, `RateLimits`;
  - Task 4: `MessageReader`, `ReaderUnavailable`, `GeminiReader`;
  - `bot_text.BUSY_TEXT` and `bot_text.AI_DOWN_TEXT`.
- Produces:
  - `DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"`
  - `ChatService(reader: MessageReader, memory: ChatMemory, limits: RateLimits)`, with:
    - `async reply(chat_id: int, message: str, spots: Sequence[Spot], today: date) -> Screen`;
    - `forget(chat_id: int) -> None`.
  - `build_chat_service(api_key: str, model: str, per_minute: int, per_day: int, today_fn: Callable[[], date]) -> ChatService`, which uses a `GeminiReader`, a `ChatMemory()` and `RateLimits(per_minute=..., per_day=..., today_fn=today_fn)`.

`reply` does the following, in order:
1. If `limits.try_acquire(chat_id)` is false, return `Screen(BUSY_TEXT, ())`. The reader isn't called.
2. Read `state = memory.get(chat_id)`.
3. Call `await reader.read(build_prompt(message, state, sheet_options(spots), today))`, then `parse_reading`. A `ReaderUnavailable` or a `ValueError` gives `Screen(AI_DOWN_TEXT, ())`, logged at WARNING with only the reason, and the memory is left unchanged.
4. Call `apply_reading`. A `turn.state` of `None` clears the memory; otherwise `memory.put(chat_id, turn.state)`.
5. Return `render_turn(turn, spots, today, first=state is None)`.

- [ ] **Step 1: Write the failing tests in `tests/test_chat_service.py`**

- Use `IsolatedAsyncioTestCase`.
- `FakeReader` returns queued dicts, or raises a queued exception, and records its prompts.
- Use a real `ChatMemory` and `RateLimits`, both with a fake clock.
- Spots and `TODAY` are as in Task 1.

- `test_conversation_asks_then_searches_with_notice_only_first`:
  - first reply, to `{"intent": "search", "category": "Cafe", "area": "BGC", "budget_word": True}`: the text starts with `NOTICE_TEXT` and ends with `ASK_AMOUNT_TEXT`;
  - second reply, to `{"intent": "search", "amount": 300, "basis": "per person"}`: the text equals `"Searching: Cafe · BGC · up to PHP 300 per person\n\n" + format_results(search(SPOTS, SpotQuery(categories=frozenset({"Cafe"}), area="BGC", budget=Decimal("300"), basis="per person", dates=(TODAY,))))`;
  - the second prompt's `current_search.category` is `"Cafe"`.
- `test_reader_failure_replies_ai_down_keeps_state_and_logs_without_text`:
  - the memory already holds a state, and the reader raises `ReaderUnavailable("TimeoutError")`;
  - the reply is `Screen(AI_DOWN_TEXT, ())`;
  - the memory is unchanged;
  - `assertLogs("date_plan_concierge.chat_service", "WARNING")` output doesn't contain the message text `"secret plans with Ana"`.
- `test_invalid_reading_replies_ai_down`: the reader returns `{"intent": "dance"}`, and the reply is `Screen(AI_DOWN_TEXT, ())`.
- `test_limits_reply_busy_without_calling_reader`: with `RateLimits(per_chat_per_hour=1, ...)`, the second message gives `Screen(BUSY_TEXT, ())`, and the reader was called once.
- `test_forget_clears_memory_so_notice_shows_again`: after one reply, `forget(1)`, and the next reply starts with `NOTICE_TEXT`.
- `test_reset_clears_memory`: `{"intent": "reset"}` gives `Screen(RESET_TEXT, ())`, and `memory.get(1) is None`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_chat_service -v`
Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `date_plan_concierge/chat_service.py`.**

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: OK, with 6 more tests than before this task.

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/chat_service.py tests/test_chat_service.py
git commit -m "feat(chat): answer one typed message with memory and limits"
```

---

### Task 6: Wire into the bot and CLI, `chat` command, docs

**Files:**
- Modify: `date_plan_concierge/telegram_bot.py`, `tests/test_telegram_bot.py`
- Modify: `date_plan_concierge/cli.py`, `tests/test_concierge.py`
- Modify:
  - `README.md`
  - `docs/guides/run-local-prototype.md`
  - `docs/architecture/local-prototype.md`
  - `docs/features/ai-chat.md`
  - `docs/features/telegram-bot.md`
  - `.env.example`

**Interfaces:**
- Consumes: Task 5's `ChatService`, `build_chat_service`, `DEFAULT_GEMINI_MODEL`; `bot_flow.NEW_SEARCH`.
- Produces, in `telegram_bot.py`:
  - `configure_logging(*secrets: str)`:
    - redacts every non-empty secret;
    - also sets the `httpx2` logger to `WARNING`;
    - existing calls with one token keep working.
  - `BotHandlers(load_spots, today_fn, chat: ChatService | None = None)`:
    - `text` uses `chat.reply(update.effective_chat.id, update.message.text, spots, today)` and replies with `to_markup(screen)`;
    - with no `chat`, it keeps the `FALLBACK_TEXT` reply;
    - a snapshot load failure replies `UNAVAILABLE_TEXT` and logs it, without calling `chat.reply`;
    - `start` (`/start` and `/find`) calls `chat.forget(chat_id)`;
    - `tap` calls `chat.forget(chat_id)` when `data == NEW_SEARCH`.
  - `build_application(token, database, today_fn, chat=None)`
  - `run(token: str, database: Path, today_fn, chat: ChatService | None = None, secrets: tuple[str, ...] = ())`, which calls `configure_logging(token, *secrets)`.
- Produces, in `cli.py`:
  - **`bot`:**
    - Reads `GEMINI_API_KEY`, stripped.
    - If it's set, reads `GEMINI_MODEL` (default `DEFAULT_GEMINI_MODEL`), `GEMINI_MAX_PER_MINUTE` (default 10) and `GEMINI_MAX_PER_DAY` (default 200). A value that isn't a positive whole number raises `ValueError(f"{name} must be a positive whole number.")`, which exits 2.
    - With a key, calls `run(token, args.database, _today_in_manila, build_chat_service(key, model, per_minute, per_day, _today_in_manila), (key,))`.
    - Without a key, prints `"Note: GEMINI_API_KEY is not set, so typed messages will point to /find."` to stderr, then calls `run(token, args.database, _today_in_manila)`.
  - **New subcommand `chat [--database PATH]`:**
    - Requires `GEMINI_API_KEY`; otherwise raises `ValueError("Set GEMINI_API_KEY to use the chat command.")`.
    - Builds the service the same way, with chat ID `0`.
    - Reads lines with `input("> ")` until `EOFError`, skipping blank lines.
    - For each line, prints the reply text and then a blank line, reloading spots per line (an unavailable snapshot prints `UNAVAILABLE_TEXT`).
    - Exits 0. Add `"chat"` to `main`'s pre-CSV command set.

- [ ] **Step 1: Write the failing tests**

In `tests/test_telegram_bot.py`, using the existing fakes and an `AsyncMock`-based fake `ChatService` (`reply` returns `Screen("typed reply", ((Button("New search", NEW_SEARCH),),))`; `forget` is a `Mock`), and with `update.effective_chat.id = 42`:
- `test_text_uses_chat_service_when_configured`: `reply` was awaited with `(42, "cheap cafe", SPOTS, TODAY)`, and `reply_text` was awaited with `"typed reply"` and the flattened markup.
- `test_text_without_chat_keeps_fallback`: the existing behavior, still asserted.
- `test_text_with_unavailable_snapshot_skips_chat`: the reply is `UNAVAILABLE_TEXT`, and `reply` was not awaited.
- `test_start_and_new_search_tap_forget_typed_chat`:
  - `start` calls `forget(42)`;
  - a tap with `NEW_SEARCH` calls `forget(42)`;
  - a tap with a category button's data doesn't.
- `test_configure_logging_redacts_every_secret`: with `configure_logging("TOKEN", "GEMKEY")`, a record containing both is formatted with neither. Restore the logging state afterwards.

In `tests/test_concierge.py`:
- `test_bot_command_builds_chat_service_when_gemini_key_set`:
  - environment `TELEGRAM_BOT_TOKEN="123:abc"`, `GEMINI_API_KEY="gem"`, `GEMINI_MAX_PER_MINUTE="5"`;
  - patch `date_plan_concierge.telegram_bot.run` and `date_plan_concierge.chat_service.build_chat_service`;
  - `build_chat_service` was called with `("gem", DEFAULT_GEMINI_MODEL, 5, 200, <callable>)`;
  - `run` received its return value and `secrets == ("gem",)`.
- `test_bot_command_without_gemini_key_notes_buttons_only`: `run` was called without `chat`, and stderr contains `"GEMINI_API_KEY is not set"`.
- `test_bot_command_rejects_bad_gemini_limit`: `GEMINI_MAX_PER_DAY="lots"` exits 2, with `"GEMINI_MAX_PER_DAY must be a positive whole number."` on stderr.
- `test_chat_command_prints_replies_until_eof`:
  - patch `build_chat_service` to return a `ChatService` with a fake reader returning `{"intent": "other"}`;
  - patch `builtins.input` with `side_effect=["hello", "", EOFError]`;
  - use a snapshot in a temp database;
  - stdout contains `NOTICE_TEXT` and `OTHER_TEXT`, and the exit code is 0.
- `test_chat_command_requires_gemini_key`: exits 2, with `"GEMINI_API_KEY"` on stderr.

Patch the environment with `patch.dict("os.environ", {...}, clear=True)` so the real `.env` values never leak into tests. `main()` doesn't load `.env`; only `__main__` does.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_telegram_bot tests.test_concierge -v`
Expected: the new tests fail; existing tests pass.

- [ ] **Step 3: Implement the wiring** to the interfaces above.

- [ ] **Step 4: Run the full suite and smoke-check**

Run: `python -m unittest` and `python -W error::ResourceWarning -m unittest`
Expected: OK, with 10 more tests than before this task.

Run: `env -u GEMINI_API_KEY python -c "from date_plan_concierge.cli import main; raise SystemExit(main(['chat']))"; echo "exit $?"`
Expected: `Error: Set GEMINI_API_KEY to use the chat command.` and `exit 2`.

- [ ] **Step 5: Update docs**

- **`.env.example`:** add `GEMINI_API_KEY=your-gemini-api-key` and a commented `# GEMINI_MODEL=gemini-3.5-flash-lite`.
- **`README.md` and `docs/guides/run-local-prototype.md`:** add a "Typed requests with Gemini" section covering:
  - getting a free API key in Google AI Studio;
  - putting `GEMINI_API_KEY` in `.env`;
  - the optional `GEMINI_MODEL`, `GEMINI_MAX_PER_MINUTE` and `GEMINI_MAX_PER_DAY`;
  - trying it with `python -m date_plan_concierge chat`;
  - Google's free-tier data use, the 18+ rule, and the EEA/UK/Swiss paid-tier rule;
  - that without a key the bot is buttons only.

  Set `Last Updated: 2026-12-14`.
- **`docs/architecture/local-prototype.md`:** add package-table rows for `chat_logic`, `chat_memory`, `gemini_reader` and `chat_service`, and the flow line "Typed message → telegram_bot → chat_service → gemini_reader (Gemini) → chat_logic → search → bot_text". Set `Last Updated: 2026-12-14`.
- **`docs/features/ai-chat.md`:** set `Status: Complete`.
- **`docs/features/telegram-bot.md`:** in its Implementation notes, add one line saying typed chats now keep a short in-memory search per chat (see `ai-chat.md`).

- [ ] **Step 6: Commit**

```bash
git add date_plan_concierge/telegram_bot.py date_plan_concierge/cli.py tests/test_telegram_bot.py tests/test_concierge.py README.md docs/guides/run-local-prototype.md docs/architecture/local-prototype.md docs/features/ai-chat.md docs/features/telegram-bot.md .env.example
git commit -m "feat(bot): answer typed messages with Gemini and add chat command"
```
