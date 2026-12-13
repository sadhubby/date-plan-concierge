# Telegram Bot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A button-driven Telegram bot (`python -m date_plan_concierge bot`) that turns taps into a `SpotQuery`, runs `search()`, and replies with the results.

**Architecture:** Two pure modules hold all the logic: `bot_text.py` turns a `SearchResult` into message text, and `bot_flow.py` decides which screen (text + buttons) follows each tap, carrying every choice inside the buttons' callback data. A thin `telegram_bot.py` adapter wires those screens to `python-telegram-bot` with long polling and reloads the SQLite snapshot on every update. `cli.py` gains a `bot` subcommand.

**Tech Stack:** Python ≥3.10; `python-telegram-bot` (v21+, async); `unittest` (`IsolatedAsyncioTestCase` and `unittest.mock` for the adapter).

**Spec:** `docs/features/telegram-bot.md` (builds on `docs/features/spot-query.md`)

## Global Constraints

- Python 3.10+ syntax. The only new runtime dependency is `python-telegram-bot>=21.0,<23` in `pyproject.toml`.
- `bot_text.py` and `bot_flow.py` import nothing from `telegram` and do no I/O (no network, files, clock, printing).
- Messages are plain text: never set `parse_mode`.
- The token is read only from the `TELEGRAM_BOT_TOKEN` environment variable; it is never logged, printed or committed. The `httpx` logger is set to `WARNING` (at `INFO` it logs request URLs, which contain the token).
- Every button's callback data is at most 64 bytes when UTF-8 encoded.
- "Today" is the Asia/Manila date, computed on every update, never once at startup.
- The bot stores nothing per user; all state travels in callback data.
- Tests make no network calls. Run them with `python -m unittest` from the repo root.
- Work happens on branch `feat/telegram-bot`. The controller creates it and commits the spec and this plan before Task 1.
- Commit messages follow the repo's conventional style and end with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A tap on an old button after a sync removed its category or area must restart at the category step with a notice, not crash or show the wrong category. → Task 2 `test_stale_category_tap_restarts`.
2. Garbage or tampered callback data must restart the same way. → Task 2 `test_malformed_data_restarts`.
3. Long or non-ASCII category and area names must still fit Telegram's 64-byte callback limit and round-trip to results. → Task 2 `test_callback_data_fits_64_bytes_for_long_names`.
4. An expired or undated pop-up must not appear under a normal category, while one running today does. → Task 2 `test_expired_popup_hidden_under_category_running_one_shown`.
5. A missing snapshot must give the user the "unavailable" reply, log the error, and leave no empty database file behind. → Task 3 `test_unavailable_snapshot_replies_and_logs`, `test_spot_loader_does_not_create_missing_database`.

---

### Task 1: Result text (`bot_text.py`)

**Files:**
- Create: `date_plan_concierge/bot_text.py`
- Create: `tests/test_bot_text.py`

**Interfaces:**
- Consumes: `search.Match`, `search.SearchResult`, `matching.format_price`; `tests.factories.make_spot`.
- Produces:
  - `format_results(result: SearchResult, limit: int = 10) -> str`
  - Constants: `WELCOME_TEXT = "Hi! I help you find date spots in Metro Manila. What are you looking for?"`, `EMPTY_TEXT = "No spot in the sheet matches that yet."`, `UNAVAILABLE_TEXT = "The spot list is unavailable right now. Please try again later."`, plus `HELP_TEXT`, `FALLBACK_TEXT` and `STALE_TEXT` (wording is the builder's; `HELP_TEXT` and `FALLBACK_TEXT` must contain `/find`; `STALE_TEXT` says the button was out of date and the search is starting again).

Format, per spot, in result order (`matches` then `needs_check`), with spots separated by one blank line:

```
<prefix><name> (<area>) — <format_price(spot)><suffix>
<location_detail>            ← only if not blank
<address_or_map_link>        ← only if not blank
```

- Definite and no-budget matches: no prefix, no suffix.
- `possible`: prefix `"Might fit: "`, suffix `" (<notes joined by '; '>)"`.
- `needs_check` entries: prefix `"Check price: "`, same suffix.
- Blank area: drop the ` (<area>)` part.
- Cap: show at most `limit` spots, matches first, then needs-check entries in the room left. When any are cut, add a blank line and `"…and <parts>. Narrow your search to see them."`, where `<parts>` joins the non-zero of `"<n> more that fit"` and `"<m> more that need a price check"` with `" and "`.
- No matches and no needs-check entries: return `EMPTY_TEXT`.

- [ ] **Step 1: Write the failing tests in `tests/test_bot_text.py`**

Helpers: `def match(spot, price=None, notes=()): return Match(spot, price, notes)`.

```python
def test_definite_match_lists_name_area_price_location_and_link(self):
    spot = make_spot(name="Kape Co", area="BGC", location_detail="Bonifacio High Street",
                     address_or_map_link="https://maps.example/kape")
    text = format_results(SearchResult((match(spot, "definite"),), ()))
    self.assertEqual(text, "Kape Co (BGC) — PHP 100-500 per item\nBonifacio High Street\nhttps://maps.example/kape")

def test_possible_and_needs_check_are_labeled_with_their_note(self):
    brew = make_spot(id="B", name="Brew Lab", max_spend_php=Decimal("700"))
    den = make_spot(id="D", name="Den", min_spend_php=None, max_spend_php=None)
    result = SearchResult((match(brew, "possible", ("price range crosses budget",)),),
                          (match(den, "unknown", ("price not recorded",)),))
    self.assertEqual(format_results(result),
        "Might fit: Brew Lab (BGC) — PHP 100-700 per item (price range crosses budget)\n\n"
        "Check price: Den (BGC) — price not recorded (price not recorded)")

def test_blank_area_location_and_link_are_omitted(self):
    spot = make_spot(name="Nowhere", area="")
    self.assertEqual(format_results(SearchResult((match(spot),), ())), "Nowhere — PHP 100-500 per item")

def test_empty_result_message(self):
    self.assertEqual(format_results(SearchResult((), ())), EMPTY_TEXT)

def test_results_capped_at_ten_matches_first(self):
    fits = tuple(match(make_spot(id=f"M{i}", name=f"Fit {i}")) for i in range(12))
    checks = tuple(match(make_spot(id=f"C{i}", name=f"Check {i}"), "unknown", ("price not recorded",)) for i in range(3))
    text = format_results(SearchResult(fits, checks))
    self.assertIn("Fit 9 (BGC)", text)
    self.assertNotIn("Fit 10 (BGC)", text)
    self.assertNotIn("Check 0", text)
    self.assertTrue(text.endswith("\n\n…and 2 more that fit and 3 more that need a price check. Narrow your search to see them."))

def test_cut_line_omits_zero_counts(self):
    fits = tuple(match(make_spot(id=f"M{i}", name=f"Fit {i}")) for i in range(8))
    checks = tuple(match(make_spot(id=f"C{i}", name=f"Check {i}"), "unknown", ("price not recorded",)) for i in range(5))
    text = format_results(SearchResult(fits, checks))
    self.assertIn("Check price: Check 1 (BGC)", text)
    self.assertNotIn("Check 2 (BGC)", text)
    self.assertTrue(text.endswith("\n\n…and 3 more that need a price check. Narrow your search to see them."))

def test_help_and_fallback_point_to_find(self):
    self.assertIn("/find", HELP_TEXT)
    self.assertIn("/find", FALLBACK_TEXT)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_bot_text -v`
Expected: ERROR, `ModuleNotFoundError` for `date_plan_concierge.bot_text`.

- [ ] **Step 3: Implement `date_plan_concierge/bot_text.py`** as specified above.

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: `Ran 33 tests` … `OK`

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/bot_text.py tests/test_bot_text.py
git commit -m "feat(bot): format search results as message text"
```

---

### Task 2: Conversation flow (`bot_flow.py`)

**Files:**
- Create: `date_plan_concierge/bot_flow.py`
- Create: `tests/test_bot_flow.py`

**Interfaces:**
- Consumes: Task 1's `format_results`, `WELCOME_TEXT`, `STALE_TEXT`; `search.SpotQuery`, `search.search`; `matching.is_popup`, `matching.next_weekend`, `matching.normalize`.
- Produces:
  - `Button(label: str, data: str)`, a frozen dataclass.
  - `Screen(text: str, buttons: tuple[tuple[Button, ...], ...])`, a frozen dataclass whose `buttons` are rows.
  - `Choices(category: str | None = None, popups: bool = False, when: str | None = None, area: str | None = None, basis: str | None = None, budget: Decimal | None = None)`, a frozen dataclass. `when` is `"today"` or `"weekend"`; `None` category, area or basis mean Anything, Anywhere and No limit.
  - `build_query(choices: Choices, today: date) -> SpotQuery`
  - `start_screen(spots: Sequence[Spot], today: date) -> Screen`
  - `handle_tap(data: str, spots: Sequence[Spot], today: date) -> Screen`
  - `NEW_SEARCH: str`, the callback data of the `New search` button.

Rules:

- **`build_query`:** `popups=True` gives `SpotQuery(popups_only=True, dates=(today,) or next_weekend(today), …)`. Otherwise `dates=(today,)`, plus `categories=frozenset({category})` when a category is set. `area`, `basis` and `budget` (inclusive) are passed through when set.
- **Screens, in order:**
  - Category: text `WELCOME_TEXT`. Labels are the categories of `search(spots, SpotQuery(dates=(today,))).matches` in first-seen order, excluding any whose `normalize()` is `"marketpopup"`. Then `Pop-ups` if any active spot `is_popup`, then `Anything`.
  - When (Pop-ups only): text `"When?"`, buttons `Today` and `This weekend`.
  - Where: text `"Where?"`. Labels are the non-blank areas, in first-seen order, of `search(spots, build_query(choices so far, today)).matches`, then `Anywhere`.
  - Budget: text `"Budget?"`, buttons `No limit`, `Per person`, `Per item`, `Per group`. The bases are `"per person"`, `"per item"` and `"per group"`.
  - Amount: text `f"Up to how much, {basis}?"`, buttons `Up to 300`, `Up to 500`, `Up to 1,000`, `Up to 2,000`.
  - Results: text `format_results(search(spots, build_query(choices, today)))`, buttons `((Button("New search", NEW_SEARCH),),)`.
- **Callback data:** the encoding is the builder's call. It must be versioned, at most 64 UTF-8 bytes, and refer to sheet values (category, area) by a short digest of their `normalize()`d text rather than the text itself. Decoding resolves a digest against the options the current snapshot offers for that step.
- **`handle_tap`:**
  - `NEW_SEARCH` returns `start_screen(...)`.
  - Any data that is not exactly what the encoder produces for a state reachable with the current spots returns `Screen(STALE_TEXT + "\n\n" + WELCOME_TEXT, start_screen(...).buttons)`. That covers bad version, malformed input, extra characters, and an unknown digest.
- Row layout is the builder's call; tests flatten rows.

- [ ] **Step 1: Write the failing tests in `tests/test_bot_flow.py`**

Fixtures: `TODAY = date(2026, 12, 10)` (Thursday), `SAT = date(2026, 12, 12)`, `SUN = date(2026, 12, 13)`. Spots:

```python
cafe_bgc = make_spot(id="C1", name="Kape Co", category="Cafe", area="BGC")
food_mak = make_spot(id="F1", name="Grill", category="Food", area="Makati")
cafe_mak = make_spot(id="C2", name="Brew", category="Cafe", area="Makati")
gift_mak = make_spot(id="G1", name="Gifts", category="Gift Shop", area="Makati")
closed = make_spot(id="A1", category="Activity", status="Closed")
SPOTS = [cafe_bgc, food_mak, cafe_mak, gift_mak, closed]
```

Helpers: `labels(screen)` flattens button labels; `button(screen, label)` finds one; `tap(screen, label, spots, today=TODAY)` returns `handle_tap(button(screen, label).data, spots, today)`.

```python
def test_start_screen_lists_categories_in_sheet_order_then_anything(self):
    screen = start_screen(SPOTS, TODAY)
    self.assertEqual(screen.text, WELCOME_TEXT)
    self.assertEqual(labels(screen), ["Cafe", "Food", "Gift Shop", "Anything"])

def test_popups_button_replaces_the_sheet_popup_category(self):
    fair = make_spot(id="P1", name="Paper Fair", category="Market/Pop-up", area="Makati", start_date=TODAY, end_date=TODAY)
    self.assertEqual(labels(start_screen(SPOTS + [fair], TODAY)), ["Cafe", "Food", "Gift Shop", "Pop-ups", "Anything"])

def test_category_with_only_expired_popups_gets_no_button(self):
    old = make_spot(id="W1", category="Workshop", is_temporary=True, start_date=date(2026, 11, 1), end_date=date(2026, 11, 2))
    self.assertNotIn("Workshop", labels(start_screen(SPOTS + [old], TODAY)))

def test_no_limit_flow_lists_category_areas_then_results(self):
    where = tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS)
    self.assertEqual((where.text, labels(where)), ("Where?", ["BGC", "Makati", "Anywhere"]))
    budget = tap(where, "BGC", SPOTS)
    self.assertEqual((budget.text, labels(budget)), ("Budget?", ["No limit", "Per person", "Per item", "Per group"]))
    results = tap(budget, "No limit", SPOTS)
    expected = search(SPOTS, SpotQuery(categories=frozenset({"Cafe"}), area="BGC", dates=(TODAY,)))
    self.assertEqual(results.text, format_results(expected))
    self.assertEqual(results.buttons, ((Button("New search", NEW_SEARCH),),))

def test_budget_flow_uses_basis_and_amount(self):
    budget = tap(tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS), "Anywhere", SPOTS)
    amount = tap(budget, "Per item", SPOTS)
    self.assertEqual((amount.text, labels(amount)), ("Up to how much, per item?", ["Up to 300", "Up to 500", "Up to 1,000", "Up to 2,000"]))
    results = tap(amount, "Up to 500", SPOTS)
    expected = search(SPOTS, SpotQuery(categories=frozenset({"Cafe"}), dates=(TODAY,), basis="per item", budget=Decimal("500")))
    self.assertEqual(results.text, format_results(expected))

def test_popups_flow_asks_when_and_filters_by_weekend(self):
    today_fair = make_spot(id="P1", name="Paper Fair", category="Market/Pop-up", area="Makati", start_date=TODAY, end_date=TODAY)
    night = make_spot(id="P2", name="Night Market", category="Market/Pop-up", area="Manila", start_date=SAT, end_date=SUN)
    spots = SPOTS + [today_fair, night]
    when = tap(start_screen(spots, TODAY), "Pop-ups", spots)
    self.assertEqual((when.text, labels(when)), ("When?", ["Today", "This weekend"]))
    where = tap(when, "This weekend", spots)
    self.assertEqual(labels(where), ["Manila", "Anywhere"])
    results = tap(tap(where, "Anywhere", spots), "No limit", spots)
    self.assertIn("Night Market", results.text)
    self.assertNotIn("Paper Fair", results.text)

def test_build_query_passes_today_outside_popups(self):
    self.assertEqual(build_query(Choices(), TODAY), SpotQuery(dates=(TODAY,)))
    self.assertEqual(build_query(Choices(category="Cafe", area="BGC"), TODAY),
                     SpotQuery(categories=frozenset({"Cafe"}), area="BGC", dates=(TODAY,)))
    self.assertEqual(build_query(Choices(popups=True, when="today"), TODAY), SpotQuery(popups_only=True, dates=(TODAY,)))
    self.assertEqual(build_query(Choices(popups=True, when="weekend"), TODAY), SpotQuery(popups_only=True, dates=(SAT, SUN)))
    self.assertEqual(build_query(Choices(basis="per item", budget=Decimal("500")), TODAY),
                     SpotQuery(dates=(TODAY,), basis="per item", budget=Decimal("500")))

def test_expired_popup_hidden_under_category_running_one_shown(self):
    expired = make_spot(id="P3", name="Old Cafe Popup", category="Cafe", is_temporary=True, start_date=date(2026, 11, 1), end_date=date(2026, 11, 2))
    running = make_spot(id="P4", name="Cafe Popup", category="Cafe", is_temporary=True, start_date=TODAY, end_date=TODAY)
    spots = [expired, running]
    results = tap(tap(tap(start_screen(spots, TODAY), "Cafe", spots), "Anywhere", spots), "No limit", spots)
    self.assertIn("Cafe Popup (BGC)", results.text)
    self.assertNotIn("Old Cafe Popup", results.text)

def test_new_search_returns_start_screen(self):
    self.assertEqual(handle_tap(NEW_SEARCH, SPOTS, TODAY), start_screen(SPOTS, TODAY))

def test_stale_category_tap_restarts(self):
    cafe_data = button(start_screen([cafe_bgc], TODAY), "Cafe").data
    screen = handle_tap(cafe_data, [food_mak], TODAY)
    self.assertEqual(screen, Screen(STALE_TEXT + "\n\n" + WELCOME_TEXT, start_screen([food_mak], TODAY).buttons))

def test_malformed_data_restarts(self):
    cafe_data = button(start_screen(SPOTS, TODAY), "Cafe").data
    for data in ("", "garbage", "x" * 64, "\x00", cafe_data + "junk"):
        with self.subTest(data=data):
            self.assertEqual(handle_tap(data, SPOTS, TODAY).text, STALE_TEXT + "\n\n" + WELCOME_TEXT)

def test_callback_data_fits_64_bytes_for_long_names(self):
    spot = make_spot(name="Clay Corner", min_spend_php=Decimal("100"), max_spend_php=Decimal("500"), spend_basis="per group",
                     category="Handmade Ceramics & Pottery Studios — Weekend Édition Ñ" * 2,
                     area="Parañaque City South Coastal Road District Área Ñ" * 2)
    spots = [spot]
    screens = [start_screen(spots, TODAY)]
    for label in (spot.category, spot.area, "Per group", "Up to 2,000"):
        screens.append(tap(screens[-1], label, spots))
    for screen in screens:
        for b in (b for row in screen.buttons for b in row):
            self.assertLessEqual(len(b.data.encode("utf-8")), 64, b.label)
    self.assertIn("Clay Corner", screens[-1].text)  # the round trip reached the results
    self.assertEqual(screens[-1].buttons, ((Button("New search", NEW_SEARCH),),))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_bot_flow -v`
Expected: ERROR, `ModuleNotFoundError` for `date_plan_concierge.bot_flow`.

- [ ] **Step 3: Implement `date_plan_concierge/bot_flow.py`** to the rules above. Use `hashlib` for the digest; no other new imports outside the standard library and the package.

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: `Ran 45 tests` … `OK`

- [ ] **Step 5: Commit**

```bash
git add date_plan_concierge/bot_flow.py tests/test_bot_flow.py
git commit -m "feat(bot): add button conversation flow over search()"
```

---

### Task 3: Telegram adapter (`telegram_bot.py`)

**Files:**
- Modify: `pyproject.toml`: add `"python-telegram-bot>=21.0,<23"` to `dependencies`.
- Create: `date_plan_concierge/telegram_bot.py`
- Create: `tests/test_telegram_bot.py`

**Interfaces:**
- Consumes: Task 2's `Screen`, `Button`, `start_screen`, `handle_tap`; Task 1's `HELP_TEXT`, `FALLBACK_TEXT`, `UNAVAILABLE_TEXT`; `repository.load_spots`, `repository.replace_spots` (tests).
- Produces:
  - `spot_loader(database: Path) -> Callable[[], list[Spot]]`. The returned callable raises `FileNotFoundError` without touching the path when the file is missing (so `sqlite3.connect` never creates it); otherwise it returns `repository.load_spots(database)`.
  - `load_screen(build: Callable[[list[Spot]], Screen], load_spots: Callable[[], list[Spot]]) -> Screen`. On `OSError`, `sqlite3.Error` or `ValueError` it logs with `logger.exception` (`logger = logging.getLogger(__name__)`) and returns `Screen(UNAVAILABLE_TEXT, ())`.
  - `to_markup(screen: Screen) -> InlineKeyboardMarkup | None`, which is `None` when there are no buttons.
  - `class BotHandlers(load_spots: Callable[[], list[Spot]], today_fn: Callable[[], date])` with async methods `start`, `help`, `tap` and `text`, each `(update, context) -> None`:
    - `start` (for `/start` and `/find`): `update.message.reply_text(screen.text, reply_markup=to_markup(screen))`.
    - `help`: `update.message.reply_text(HELP_TEXT)`.
    - `tap`: `await update.callback_query.answer()`, then `edit_message_text(screen.text, reply_markup=to_markup(screen))` for `handle_tap(data, spots, today)`. A `telegram.error.BadRequest` whose message contains `"not modified"` is ignored; other errors propagate.
    - `text`: `update.message.reply_text(FALLBACK_TEXT)`.
    - Each call runs `load_spots()` and `today_fn()` once, inside `load_screen`.
  - `configure_logging() -> None`: `logging.basicConfig(level=logging.INFO, …)` and the `httpx` logger at `WARNING`.
  - `build_application(token: str, database: Path, today_fn: Callable[[], date]) -> telegram.ext.Application`. It registers `CommandHandler(["start", "find"])`, `CommandHandler("help")`, `CallbackQueryHandler`, a `MessageHandler(filters.TEXT & ~filters.COMMAND)`, and an error handler that logs the exception.
  - `run(token: str, database: Path, today_fn: Callable[[], date]) -> None`: `configure_logging()`, then `build_application(...).run_polling()`.

- [ ] **Step 1: Add the dependency and install it**

Edit `pyproject.toml`, then run: `python -m pip install -e .`
Expected: `python -c "import telegram; print(telegram.__version__)"` prints a version `>=21` and `<23`.

- [ ] **Step 2: Write the failing tests in `tests/test_telegram_bot.py`**

Use `unittest.IsolatedAsyncioTestCase` for handler tests. Fakes: `update = MagicMock()`, with `update.message.reply_text = AsyncMock()`, `update.callback_query.answer = AsyncMock()`, `update.callback_query.edit_message_text = AsyncMock()`. Compare markups through `flat(markup) = [[(b.text, b.callback_data) for b in row] for row in markup.inline_keyboard]`. Fixtures: `TODAY = date(2026, 12, 10)`, `SPOTS = [make_spot(name="Kape Co", category="Cafe", area="BGC")]`.

- `test_to_markup_preserves_rows_labels_and_data`: `Screen("t", ((Button("A", "a"), Button("B", "b")), (Button("C", "c"),)))` flattens to `[[("A", "a"), ("B", "b")], [("C", "c")]]`; `to_markup(Screen("t", ()))` is `None`.
- `test_spot_loader_does_not_create_missing_database`: in a `TemporaryDirectory`, `spot_loader(path / "missing.sqlite3")()` raises `FileNotFoundError`, and the path still does not exist.
- `test_spot_loader_reads_existing_snapshot`: after `replace_spots(path, SPOTS)`, `spot_loader(path)()` equals `SPOTS`.
- `test_configure_logging_silences_httpx`: after `configure_logging()`, `logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING`.
- `test_start_replies_with_start_screen`: `reply_text` is awaited once with `start_screen(SPOTS, TODAY).text`, and its `reply_markup` flattens like `to_markup(start_screen(SPOTS, TODAY))`.
- `test_help_replies_with_help_text`: `reply_text` is awaited once with `HELP_TEXT`.
- `test_text_message_gets_fallback`: `reply_text` is awaited once with `FALLBACK_TEXT`.
- `test_tap_answers_and_edits_message`: data = the `Cafe` button's data. `answer` is awaited once, and `edit_message_text` is awaited with `handle_tap(data, SPOTS, TODAY).text` and the matching markup.
- `test_tap_ignores_message_not_modified`: an `edit_message_text` side effect of `BadRequest("Message is not modified: specified new message content and reply markup are exactly the same")` does not raise; `BadRequest("Chat not found")` does raise.
- `test_spots_and_today_are_read_on_every_update`: with `load_spots = Mock(return_value=SPOTS)` and `today_fn = Mock(return_value=TODAY)`, two `start` calls leave both mocks at `call_count == 2`.
- `test_unavailable_snapshot_replies_and_logs`: with `load_spots = Mock(side_effect=FileNotFoundError("data/spots.sqlite3"))`, inside `assertLogs("date_plan_concierge.telegram_bot", "ERROR")`, `start` replies with `UNAVAILABLE_TEXT` and `reply_markup=None`.
- `test_build_application_registers_commands`: `build_application("123456:TEST", Path("x.sqlite3"), lambda: TODAY)` builds without network, and the union of `CommandHandler.commands` across `app.handlers[0]` is `{"start", "find", "help"}`.

- [ ] **Step 3: Run them to verify they fail**

Run: `python -m unittest tests.test_telegram_bot -v`
Expected: ERROR, `ModuleNotFoundError` for `date_plan_concierge.telegram_bot`.

- [ ] **Step 4: Implement `date_plan_concierge/telegram_bot.py`** to the interface above.

- [ ] **Step 5: Run the full suite**

Run: `python -m unittest`
Expected: `Ran 57 tests` … `OK`, with no stray log output beyond what `assertLogs` captures.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml date_plan_concierge/telegram_bot.py tests/test_telegram_bot.py
git commit -m "feat(bot): add python-telegram-bot adapter with long polling"
```

---

### Task 4: `bot` command and docs

**Files:**
- Modify: `date_plan_concierge/cli.py` (`_build_parser`, `main`)
- Modify: `tests/test_concierge.py` (two tests)
- Modify: `README.md`, `docs/guides/run-local-prototype.md`, `docs/architecture/local-prototype.md`, `docs/features/telegram-bot.md`

**Interfaces:**
- Consumes: Task 3's `telegram_bot.run(token, database, today_fn)`.
- Produces: `python -m date_plan_concierge bot [--database PATH]`.

CLI rules:
- Add `"bot"` to the set `main` checks before falling back to the CSV command.
- The `bot` subparser has `--database`, defaulting to `DEFAULT_DATABASE` like the others.
- Read `TELEGRAM_BOT_TOKEN` and strip it. If it is empty, raise `ValueError("Set TELEGRAM_BOT_TOKEN to the token from @BotFather.")`; the existing handler prints `Error: …` and returns 2.
- Import `telegram_bot` inside the `bot` branch (so `sync` and `benchmarks` never load the library), then call `telegram_bot.run(token, args.database, _today_in_manila)` and return 0. Pass the function itself, never its result.

- [ ] **Step 1: Write the failing tests in `tests/test_concierge.py`**

```python
def test_bot_command_requires_token(self):
    stderr = StringIO()
    with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "  "}), patch("sys.stderr", stderr):
        self.assertEqual(main(["bot"]), 2)
    self.assertIn("TELEGRAM_BOT_TOKEN", stderr.getvalue())

def test_bot_command_runs_with_token_and_database(self):
    with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "123:abc"}), \
         patch("date_plan_concierge.telegram_bot.run") as run:
        self.assertEqual(main(["bot", "--database", "x.sqlite3"]), 0)
    token, database, today_fn = run.call_args.args
    self.assertEqual((token, database), ("123:abc", Path("x.sqlite3")))
    self.assertTrue(callable(today_fn))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_concierge -v`
Expected: both new tests fail (argparse rejects `bot`, or `main` treats it as a CSV path); all others pass.

- [ ] **Step 3: Implement the `bot` subcommand** to the rules above.

- [ ] **Step 4: Run the full suite and smoke-check the command**

Run: `python -m unittest`
Expected: `Ran 59 tests` … `OK`

Run: `env -u TELEGRAM_BOT_TOKEN python -m date_plan_concierge bot; echo "exit $?"`
Expected: `Error: Set TELEGRAM_BOT_TOKEN to the token from @BotFather.` then `exit 2`.

- [ ] **Step 5: Update docs**

- `README.md`:
  - Change "Telegram and AI integrations are not implemented yet." to "AI integration is not implemented yet."
  - Add a "Run the Telegram bot" section: create a bot with @BotFather (`/newbot`), `export TELEGRAM_BOT_TOKEN=…` (never commit it), run `sync`, then `python -m date_plan_concierge bot`. People can reach the bot only while this process runs; stop it with Ctrl+C.
- `docs/guides/run-local-prototype.md`: the same section, with `Last Updated: 2026-12-13`.
- `docs/architecture/local-prototype.md`:
  - Add package-table rows for `bot_text` ("Plain-text result and help messages"), `bot_flow` ("Pure button flow: screens, callback data, choices → `SpotQuery`") and `telegram_bot` ("python-telegram-bot adapter: long polling, per-update snapshot reload").
  - Add the flow line "Telegram update → telegram_bot adapter → bot_flow → search → bot_text".
  - Update the Future integration section so only hosting, scheduled sync and AI remain future work.
  - Set `Last Updated: 2026-12-13`.
- `docs/features/telegram-bot.md`: `Status: Complete`.

- [ ] **Step 6: Commit**

```bash
git add date_plan_concierge/cli.py tests/test_concierge.py README.md docs/guides/run-local-prototype.md docs/architecture/local-prototype.md docs/features/telegram-bot.md
git commit -m "feat(cli): add bot command and document running the Telegram bot"
```
