# Spot Query Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a reusable `SpotQuery` + `search(spots, query)` and rebuild the three benchmark flows on it.

**Architecture:** A new pure module `date_plan_concierge/search.py` combines the existing helpers in `matching.py` (plus two new tag helpers) into one filter-and-classify pass returning frozen result dataclasses. `benchmarks.py` keeps its prompting and printing but builds `SpotQuery` values instead of filtering inline.

**Tech Stack:** Python ≥3.10 standard library only; `unittest`.

**Spec:** `docs/features/spot-query.md`

## Global Constraints

- Python 3.10+ syntax only; no new dependencies in `pyproject.toml`.
- `search.py` performs no I/O (no printing, input, files, network).
- All new dataclasses are `@dataclass(frozen=True)`.
- Only spots with status `Active` are ever returned.
- Tests use `unittest`; run with `python -m unittest` from the repo root.
- Work on branch `feat/spot-query`, not `main`.
- Commit messages follow the repo's conventional style and end with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Empty collections (`categories=frozenset()`, `tags_any=frozenset()`, `dates=()`) must behave as "no filter", not "match nothing". → Task 1 `test_empty_filter_values_mean_no_filter`.
2. Messy sheet tags (`"Arts , Crafts,"`) must split into clean whole tags with no empty tag. → Task 1 `test_spot_tags_ignores_case_spacing_and_empty_fragments`.
3. A pop-up with only one recorded date must not match a dated query, while an undated pop-up still matches when no date is asked. → Task 1 `test_dates_filter_popups_but_not_permanent_spots`, `test_undated_popup_passes_when_no_dates_requested`.
4. A blank or whitespace basis with a budget must be rejected like a missing one. → Task 1 `test_budget_without_basis_raises`.
5. A Rockwell gift shop that exists but is over budget must not be reported as "no gift shop recorded". → Task 2 `test_rockwell_gift_over_budget_reports_none_within_budget`.

---

### Task 1: Search module with whole-tag matching

**Files:**
- Create: `tests/factories.py`
- Create: `tests/test_search.py`
- Create: `date_plan_concierge/search.py`
- Modify: `date_plan_concierge/matching.py` (append tag helpers)

**Interfaces:**
- Consumes: existing `matching.is_active`, `is_popup`, `area_matches`, `explicitly_at_landmark`, `classify_price(spot, budget, basis, *, inclusive)`, `date_range_covers`, `normalize`; `models.Spot`, `models.PriceClassification`.
- Produces:
  - `tests.factories.make_spot(**overrides) -> Spot`
  - `matching.spot_tags(spot: Spot) -> frozenset[str]` (normalized tags)
  - `matching.has_any_tag(spot: Spot, tags: Iterable[str]) -> bool`
  - `search.SpotQuery`, `search.Match`, `search.SearchResult` (fields exactly as in the spec)
  - `search.search(spots: Iterable[Spot], query: SpotQuery) -> SearchResult`

- [ ] **Step 1: Create the branch**

Run: `git switch -c feat/spot-query`
Expected: `Switched to a new branch 'feat/spot-query'`

- [ ] **Step 2: Create `tests/factories.py`**

`make_spot(**overrides)` returns `dataclasses.replace(BASE, **overrides)` where `BASE` is a `Spot` with: `id="SP-0001"`, `name="Sample"`, `category="Cafe"`, `area="BGC"`, `min_spend_php=Decimal("100")`, `max_spend_php=Decimal("500")`, `spend_basis="per item"`, `is_temporary=False`, `status="Active"`, `tags=""`, all other text fields `""`, all other dates `None`. (Existing `ConciergeTests.make_spot` stays as is.)

- [ ] **Step 3: Write the failing tests in `tests/test_search.py`**

Use `from tests.factories import make_spot`. Dates: `SAT = date(2026, 12, 5)`, `SUN = date(2026, 12, 6)`.

```python
def test_no_filters_returns_active_spots_in_sheet_order(self):
    a, closed, c = make_spot(id="A"), make_spot(id="B", status="Closed"), make_spot(id="C")
    result = search([a, closed, c], SpotQuery())
    self.assertEqual([m.spot for m in result.matches], [a, c])
    self.assertTrue(all(m.price is None and m.notes == () for m in result.matches))
    self.assertEqual(result.needs_check, ())

def test_spot_tags_ignores_case_spacing_and_empty_fragments(self):
    self.assertEqual(spot_tags(make_spot(tags="Arts , Crafts,")), frozenset({"arts", "crafts"}))
    self.assertEqual(spot_tags(make_spot(tags="")), frozenset())

def test_tags_match_whole_tags_only(self):
    crafty = make_spot(id="A", tags="Arts , Crafts,")
    untagged = make_spot(id="B", tags="")
    self.assertEqual([m.spot for m in search([crafty, untagged], SpotQuery(tags_any=frozenset({"Crafts"}))).matches], [crafty])
    self.assertEqual(search([crafty], SpotQuery(tags_any=frozenset({"art"}))).matches, ())

def test_category_area_and_landmark_filters(self):
    cafe_bgc = make_spot(id="A", category="Cafe", area="BGC")
    gift_rockwell = make_spot(id="B", category="Gift Shop", area="Makati", location_detail="Power Plant Mall, Rockwell Center")
    spots = [cafe_bgc, gift_rockwell]
    self.assertEqual([m.spot for m in search(spots, SpotQuery(categories=frozenset({"gift shop", "Food"}))).matches], [gift_rockwell])
    self.assertEqual([m.spot for m in search(spots, SpotQuery(area="bgc")).matches], [cafe_bgc])
    self.assertEqual([m.spot for m in search(spots, SpotQuery(landmark="Rockwell")).matches], [gift_rockwell])

def test_empty_filter_values_mean_no_filter(self):
    spots = [make_spot(id="A", tags="food"), make_spot(id="B", category="Activity")]
    query = SpotQuery(categories=frozenset(), tags_any=frozenset(), dates=())
    self.assertEqual([m.spot for m in search(spots, query).matches], spots)

def test_budget_groups_definite_possible_and_needs_check(self):
    possible = make_spot(id="P", max_spend_php=Decimal("900"))
    definite = make_spot(id="D", max_spend_php=Decimal("400"))
    over = make_spot(id="O", min_spend_php=Decimal("600"), max_spend_php=Decimal("900"))
    other_basis = make_spot(id="X", spend_basis="per person")
    unpriced = make_spot(id="U", min_spend_php=None, max_spend_php=None)
    query = SpotQuery(budget=Decimal("500"), basis="Per Item", budget_inclusive=False)
    result = search([possible, definite, over, other_basis, unpriced], query)
    self.assertEqual(result.matches, (
        Match(definite, "definite", ()),
        Match(possible, "possible", ("price range crosses budget",)),
    ))
    self.assertEqual(result.needs_check, (
        Match(other_basis, "incomparable", ("requested basis is Per Item, recorded basis is per person",)),
        Match(unpriced, "unknown", ("price not recorded",)),
    ))

def test_budget_without_basis_raises(self):
    for basis in (None, "", "   "):
        with self.assertRaises(ValueError):
            SpotQuery(budget=Decimal("500"), basis=basis)

def test_dates_filter_popups_but_not_permanent_spots(self):
    permanent = make_spot(id="A")
    covering = make_spot(id="B", is_temporary=True, start_date=SAT, end_date=SAT)
    start_only = make_spot(id="C", is_temporary=True, start_date=SAT)
    outside = make_spot(id="D", category="Market/Pop-up", start_date=date(2026, 12, 7), end_date=date(2026, 12, 8))
    spots = [permanent, covering, start_only, outside]
    self.assertEqual([m.spot for m in search(spots, SpotQuery(dates=(SAT, SUN))).matches], [permanent, covering])
    self.assertEqual([m.spot for m in search(spots, SpotQuery(dates=(SAT, SUN), popups_only=True)).matches], [covering])

def test_undated_popup_passes_when_no_dates_requested(self):
    popup = make_spot(is_temporary=True)
    self.assertEqual([m.spot for m in search([popup], SpotQuery(popups_only=True)).matches], [popup])
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `python -m unittest tests.test_search -v`
Expected: ERROR — `ImportError` / `ModuleNotFoundError` for `date_plan_concierge.search`.

- [ ] **Step 5: Add `spot_tags` and `has_any_tag` to `matching.py`**

`spot_tags`: split `spot.tags` on `,`, apply `normalize()`, drop empty strings. `has_any_tag`: true when `{normalize(t) for t in tags}` intersects `spot_tags(spot)`.

- [ ] **Step 6: Implement `date_plan_concierge/search.py`**

Dataclasses exactly as in the spec. `SpotQuery.__post_init__` raises `ValueError("A budget requires a spend basis.")` when `budget is not None` and `basis` is `None` or blank. Falsy collections (`None`, empty) skip their filter. `search()` order of checks: active → popups_only → categories (normalized) → area → landmark → tags → dates (only applied when `is_popup(spot)`; requires `date_range_covers` for any requested date) → price. Notes: `possible` → `"price range crosses budget"`; `incomparable` → `f"requested basis is {query.basis}, recorded basis is {spot.spend_basis or 'unknown'}"`; `unknown` → `"price not recorded"`; `definite` and no-budget → `()`. Build `matches` as all definite then all possible, each in input order.

- [ ] **Step 7: Run the full suite**

Run: `python -m unittest`
Expected: `Ran 19 tests` … `OK`

- [ ] **Step 8: Commit**

```bash
git add tests/factories.py tests/test_search.py date_plan_concierge/search.py date_plan_concierge/matching.py
git commit -m "feat(search): add SpotQuery and whole-tag search"
```

---

### Task 2: Rebuild benchmarks on `search()` and update docs

**Files:**
- Modify: `date_plan_concierge/benchmarks.py:55-160` (`run_benchmarks` body)
- Modify: `tests/test_concierge.py` (add two tests)
- Modify: `docs/features/spot-query.md`, `docs/architecture/local-prototype.md`

**Interfaces:**
- Consumes: `search.SpotQuery`, `search.search`, `search.SearchResult` (Task 1); `tests.factories.make_spot`.
- Produces: `run_benchmarks(spots, today, input_fn=input, output_fn=print) -> None`, unchanged signature.

- [ ] **Step 1: Write the failing tests in `tests/test_concierge.py`**

Add `from tests.factories import make_spot` to the imports (module-level function; distinct from the existing `self.make_spot`).

```python
def test_makati_popup_benchmark_requires_arts_or_crafts_tag(self):
    dates = dict(is_temporary=True, start_date=date(2026, 11, 29), end_date=date(2026, 12, 1))
    paper = make_spot(id="A", name="Paper Fair", area="Makati", tags="arts, workshops", **dates)
    food = make_spot(id="B", name="Food Bazaar", area="Makati", tags="food", **dates)
    output: list[str] = []
    answers = iter(("1", "1"))
    run_benchmarks([paper, food], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
    self.assertTrue(any("Match: Paper Fair" in line for line in output))
    self.assertFalse(any("Food Bazaar" in line for line in output))

def test_rockwell_gift_over_budget_reports_none_within_budget(self):
    gift = make_spot(category="Gift Shop", area="Makati", location_detail="Rockwell Center",
                     min_spend_php=Decimal("900"), max_spend_php=Decimal("1200"))
    output: list[str] = []
    answers = iter(("1", "1"))
    run_benchmarks([gift], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
    self.assertIn("  No active gift shop explicitly located at Rockwell is recorded within PHP 800 on this basis.", output)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest tests.test_concierge -v`
Expected: both new tests FAIL (Food Bazaar printed; old "No active gift shop" message not printed for an existing over-budget shop); all other tests pass.

- [ ] **Step 3: Rewrite `run_benchmarks` using `SpotQuery`/`search`**

Keep `_ask_basis`, `_print_price_candidate`, prompt text, and every existing output string unless listed here. Queries (from the spec):
1. Nearby gifts: `SpotQuery(categories=frozenset({"Gift Shop"}), landmark="Rockwell", budget=Decimal("800"), basis=gift_basis)`; print each match and each needs-check entry with `_print_price_candidate`. If both groups are empty, print `"  No active gift shop explicitly located at Rockwell is recorded within PHP 800 on this basis."`
   Rockwell pop-ups: `SpotQuery(popups_only=True, landmark="Rockwell", dates=(saturday, sunday))`; output unchanged.
   Other gifts: the nearby-gift query without `landmark`; print `result.matches` whose spot is not `explicitly_at_landmark(spot, "Rockwell")`, with the existing wording.
2. BGC cafes: `SpotQuery(categories=frozenset({"Cafe"}), area="BGC", budget=Decimal("500"), basis=cafe_basis, budget_inclusive=False)`; matches → `_print_price_candidate`; needs-check → existing "Cannot compare …" line; existing empty-message when both empty; the "'chill' vibe" disclaimer when either group is non-empty.
3. Makati pop-ups: `SpotQuery(popups_only=True, area="Makati", dates=(today,), tags_any=frozenset({"arts", "crafts"}))`; existing "Match:" and empty-message wording.

Drop imports `benchmarks.py` no longer uses.

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest`
Expected: `Ran 21 tests` … `OK`

- [ ] **Step 5: Smoke-test against the real snapshot**

Run: `printf '1\n1\n' | python -m date_plan_concierge benchmarks --today 2026-12-05`
Expected: exits 0 and prints sections 1–3 with no traceback.

- [ ] **Step 6: Update docs**

`docs/features/spot-query.md`: `Status: Complete`, note the new gift empty-message wording. `docs/architecture/local-prototype.md`: add a `date_plan_concierge.search` row to the package table ("`SpotQuery` and pure search returning grouped matches with reasons"), change the benchmark flow line to "CLI → repository or CSV adapter → benchmark queries → search → matching helpers", and set `Last Updated: 2026-12-13`.

- [ ] **Step 7: Commit**

```bash
git add date_plan_concierge/benchmarks.py tests/test_concierge.py docs/features/spot-query.md docs/architecture/local-prototype.md
git commit -m "refactor(benchmarks): build benchmark flows on search()"
```
