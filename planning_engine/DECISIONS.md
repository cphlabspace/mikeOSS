# Design Decisions

Every judgment call made beyond the literal spec, and why. Where the spec
was explicit, it was followed exactly (the two number parsers, the
service-level table, the ROP/ROQ formulas, the urgency thresholds).

## Dependencies & layout

- **PyYAML added** to the dependency list. The spec lists `pandas, numpy,
  openpyxl, click, pydantic, pytest` but also requires YAML config files;
  YAML cannot be read without it.
- **`pandas`/`numpy`** are declared (per spec) but the parsing path uses the
  standard library `csv` + `statistics` modules. Reason: row-by-row,
  human-readable error reporting and the two bespoke European number rules
  are clearer and safer in plain Python than in vectorised pandas, where a
  single bad cell silently coerces a whole column. The libraries remain
  available for any future bulk analysis.
- The engine lives in a new top-level `planning_engine/` directory. The
  surrounding repository contains an unrelated TypeScript app; nothing in
  `backend/` or `frontend/` is touched.

## Parsing

- **`parse_euro_int` returns 0 on garbage (per spec), but at row level a
  non-blank unparseable quantity skips the whole row** with a logged
  sentence instead of silently becoming 0. A blank cell is a legitimate 0;
  `"12,5"` in a quantity column is corruption and must be visible. This is
  the `_int_cell` helper in `ingest.py`.
- **Weekly sales columns are detected by the regex `Sale <week> <year>` and
  kept in file column order**, never sorted by week number. This is the
  year-boundary rule: `Sale 52 2025` must stay before `Sale 3 2026`.
- **Boolean columns** (Blocked, Show on Web) treat `yes/ja/true/1/y/x` (any
  case) as true; everything else, including blank, as false.
- **Lead-time resolution order**: brand/vendor override → ERP value if
  `0 < value ≤ max_erp_lead_time` → default. Brand match wins over vendor
  match. ERP values above the cap are flagged for Exceptions and the default
  is used.
- **Duplicate Item No.**: first occurrence kept, the rest skipped and logged.
- **Header drift** is handled by the `columns:` map in `default.yaml`; a
  missing header raises one human sentence naming the column, never a
  traceback. Extra/unmapped columns (e.g. report-specific metadata) are
  ignored.

## Classification

- **Capped series drives every statistic** (CV, ABC revenue, pattern, trend,
  rates). The raw series is retained and shown in the Full Data tab, and
  capped weeks are listed in Exceptions and the run log. Rationale: one
  promotion or stocking-order spike should not inflate every downstream
  number; auditability is preserved by keeping both.
- **Outlier cap is rounded up** (`ceil(multiple × median)`) so capping never
  trims demand more than strictly necessary.
- **Capping needs at least two non-zero weeks**; with fewer there is no
  meaningful median, so the series is left as-is.
- **ABC boundary rule**: an item is classified by the cumulative revenue
  share of the items ranked *above* it (its share is added afterwards). This
  guarantees the single largest item is always A and the item straddling a
  boundary gets the higher class. Zero-revenue items (including zero-cost)
  are always C.
- **Pattern precedence**: lumpy is tested first because its CV clause
  overlaps "erratic"; an item meeting both is the safer to route to min-max
  + human review. Then smooth/erratic (≥12 active weeks), then intermittent
  (4–11 active weeks).
- **Trend when both halves are zero → stable** (there is no demand to trend).
- **NPI definition**: the export always has 16 columns, so "less than 8
  weeks of history" is interpreted as *no sales in the first 8 weeks with
  demand appearing in the last 8* — i.e. the `new_item` trend. These items
  are flagged so the buyer uses the sales-order backlog as the demand signal.

## Reorder

- **Review gate outranks the stock gate.** New-item / end-of-life / lumpy
  A-B items go to review and are excluded from the ERP Upload tab even
  though some get an informational ROP.
- **Lumpy items use the raw (uncapped) maximum week** for the min-max ROP. A
  genuine peak is exactly the event min-max exists to cover, so it must not
  be capped here. Lumpy **A/B** → ROP = max week (flagged for review);
  lumpy **C** → ROP = 0, make-to-order (per spec).
- **Croston initial values**: `z_hat` = first non-zero demand size, `p_hat`
  = number of weeks until that first demand. Smoothing (α = 0.15) then runs
  over the subsequent demands and intervals.
- **Classic-profile Croston safety stock uses the standard deviation of the
  weekly series** (the same `daily_std` as the standard method), since
  Croston yields a demand-rate estimate but not a dispersion estimate.
  Confidence is marked *low* when fewer than 6 active weeks.
- **ROQ is `ceil(daily_rate × order_frequency_days)` and never depends on
  the stock position** — enforced and tested. Immediate need is the separate
  PO quantity.

## Statistical model profile (added on request: "apply good statistical models")

The original spec fixed three methods and said not to add forecasting beyond
them. The later request for better statistics is honoured by **keeping the
spec's formula shapes** — `ROP = lead-time demand + safety stock`,
`ROQ = daily rate × order frequency`, ROQ independent of stock — and
upgrading only the *estimators* behind them. The original formulas remain
selectable as `model_profile: classic`, so the two can be compared on the
same file (in the web app: *Plan again…*).

- **`statistical` is the default profile.** It is what was asked for, and
  for stationary demand it reproduces the classic numbers exactly (tested),
  so switching cannot move a steady item's reorder point.
- **Demand model for smooth/erratic items** is chosen per item from one
  exponential-smoothing family: constant level (α = 0, i.e. the 16-week
  average), simple exponential smoothing, damped-trend Holt (φ = 0.85).
  Selection is on one-week-ahead squared error divided by (n − fitted
  parameters), so a richer model must earn its parameters. With only 16
  observations this penalty matters; an unpenalised fit would overfit.
- **The trend model is only a candidate when a Mann-Kendall test finds a
  significant trend (5 %).** Non-parametric on purpose: a single large week
  cannot fake a trend the way it can with a regression slope. Damping keeps
  the extrapolation from running away over long lead times; forecasts are
  floored at zero.
- **Safety stock uses forecast-error variance accumulated over the lead
  time** from the model's ψ-weights (for SES this is the textbook
  `σ²·H·[1 + α(H−1) + α²(H−1)(2H−1)/6]`), not `σ·√L`, which is only right
  for the constant-level model. Fractional lead-time weeks are interpolated.
- **Intermittent items**: Croston's rate is multiplied by the
  Syntetos-Boylan factor `1 − α/2` (plain Croston is biased upward), and the
  reorder point is the service-level **quantile of a negative binomial**
  fitted by moments to lead-time demand (Poisson when not over-dispersed,
  normal above a mean of 400 where the discrete recursion adds nothing).
  The normal approximation under-protects skewed, low-volume demand at high
  service levels. This uses the table's service level directly rather than
  its z-score.
- **Demand classification was deliberately left as specified** (CV and
  active-week thresholds) rather than switched to the Syntetos-Boylan-Croston
  ADI/CV² scheme. SBC would move many A/B items into "lumpy", which the
  spec's gate sends to manual review — a large behavioural change that was
  not asked for.
- **Protection interval stays the lead time**, not lead time + review
  period. With ROQ = one order cycle of demand and NAV checking the reorder
  point continuously, the policy is (s, Q), for which the lead time is the
  correct interval.
- **Lead-time uncertainty (`lead_time_cv`) is implemented but defaults to
  0.** The term `(daily rate × cv × L)²` is standard, and on long sea lanes
  it can dominate safety stock (a 20 % CV on a 60-day lane roughly
  quadruples it). Switching that on by default from a guessed value would
  change inventory investment materially without evidence, so it is an
  explicit setting to be filled from measured supplier performance.
- **Not done:** no seasonality (16 weeks cannot identify it), no ROQ
  optimisation such as EOQ (no ordering/holding cost data, and the spec
  rules it out), no fill-rate service definition.

## Urgency

- **Ladder evaluation order**: DEAD (no 16-week sales) is checked first,
  then CRITICAL (< lead time), SOON (< lead time + order frequency),
  NEXT_CYCLE (< target), EXCESS (> 2× target), else ADEQUATE. An item with
  no sales and an empty shelf is ADEQUATE (nothing wrong with zero stock of
  something nobody buys); with stock on the shelf it is DEAD.
- **Negative inventory** is treated as 0 for days-of-stock (so it shows as
  CRITICAL, not a negative cover) and flagged in Exceptions; the raw value
  is kept for `inventory_position`.

## Reporting

- **Days of stock of infinity** (no demand) is written as `∞` because Excel
  cannot store a float infinity.
- **Exceptions has one row per (item, reason)** so an item with several
  problems appears several times — easier to filter by category than to pack
  reasons into one cell.
- **vs Current ROP is sorted by `|ΔROP| × cost_price`** (money impact) so the
  most valuable corrections are at the top.
- **ERP Upload is deliberately unstyled** (header text only) for clean NAV/BC
  bulk import, and contains only `stock`-gated items with a model ROP.

- **Sentences written for buyers use European number formatting**
  (`3.877 days`, not `3,877 days`) through one `euro()` helper, so text
  never disagrees with the European-formatted data beside it.
- **Text from the ERP can never become a formula** in an export: Excel
  cells are forced to text type, CSV cells starting with `= + - @` are
  prefixed with an apostrophe.

## Web application (added on request)

The original spec excluded a web UI and databases; a later request asked for
web-based software, which supersedes that line. Choices made:

- **FastAPI + a dependency-free single-page UI** served by the same
  process, started with `plan serve`. No Node build step and no CDN: it
  installs with `pip` and works on an isolated network.
- **A run = the uploaded file + the configuration frozen at upload.**
  Results are recomputed deterministically and cached in memory, never
  stored. Consequence: changing settings later cannot silently change an
  old run's numbers, and there is no stored result to drift from the code.
- **SQLite + files in one data folder** (runs index, settings, overrides,
  activity log). No database server to operate; backing up is copying a
  folder. Single-process by design.
- **Planner overrides are keyed by item, not by run,** and persist across
  runs until removed. A planner's decision ("customer project, hold 400")
  should not be lost with next week's upload. They are always shown next to
  the untouched model value, with who/when/why, so a stale override is
  visible rather than hidden.
- **An override on a review / not-stocked item puts it into the ERP
  upload.** The review gate asks for a human decision; an override is that
  decision.
- **"Planned" ROP/ROQ** (override, else the model value for stock-qualified
  items) drives order quantities, the comparison view and the ERP upload.
  Urgency is unchanged by an override because it describes stock versus
  demand, not policy.
- **Filters live in the URL** so a filtered list can be bookmarked or sent
  to a colleague.
- **Security defaults:** binds to localhost; refuses a network address
  without sign-in unless `--allow-anonymous` is given; optional HTTP Basic
  users from `PLAN_WEB_USERS`; writes require a custom header (CSRF);
  strict Content-Security-Policy; the UI builds DOM nodes and never injects
  HTML strings; 50 MB upload limit.
- **Known limits, stated plainly:** passwords are supplied in an
  environment variable and compared in plain form (no hashing, no roles, no
  SSO); the server speaks HTTP, so TLS must come from a reverse proxy; one
  process, not benchmarked under concurrent load. These are the next steps
  for a wider rollout, not hidden gaps.
- **Web packages are core dependencies** (`fastapi`, `uvicorn`,
  `python-multipart`), so the three-step install gives the whole product.

## Documentation

- The README shows **screenshots of the web application** (taken from the
  synthetic fixture, no real data) and fenced terminal transcripts for the
  command line.

## Fixture

- `tests/fixtures/sample_export.txt` is written as **Latin-1 with CRLF line
  endings** and Danish characters (æøå) so the encoding-fallback path is
  exercised by the real fixture, matching production exports.
- It contains **50 unique SKUs plus one duplicate row** (51 data rows) so the
  duplicate-handling path is covered end-to-end.
