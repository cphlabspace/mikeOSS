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
- **Croston safety stock uses the standard-deviation of the weekly series**
  (the same `daily_std` as the standard method), since Croston yields a
  demand-rate estimate but not a dispersion estimate. Confidence is marked
  *low* when fewer than 6 active weeks.
- **ROQ is `ceil(daily_rate × order_frequency_days)` and never depends on
  the stock position** — enforced and tested. Immediate need is the separate
  PO quantity.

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

## Documentation

- The README uses **fenced terminal transcripts instead of screenshots** —
  the engine is a CLI with no GUI to capture, and copy-pasteable text is more
  useful to a buyer than images.

## Fixture

- `tests/fixtures/sample_export.txt` is written as **Latin-1 with CRLF line
  endings** and Danish characters (æøå) so the encoding-fallback path is
  exercised by the real fixture, matching production exports.
- It contains **50 unique SKUs plus one duplicate row** (51 data rows) so the
  duplicate-handling path is covered end-to-end.
