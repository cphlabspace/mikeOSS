# Inventory Planning Engine

This tool turns the 16-week sales export from NAV / Business Central into a
ready-to-use planning workbook. It works out, for every item, how much stock
to keep (the **reorder point**) and how much to buy each cycle (the
**reorder quantity**), tells you what to order **right now**, and points out
problem stock — dead items, ghost reorder points, overstock and stockouts.

It replaces the old SO99 subscription and the 2015 Excel sheet. You do not
need to know anything about programming to use it.

---

## 1. Install (three steps, once)

You need Python 3.11 or newer. Then, in a terminal, from this folder:

```
# 1. (optional but recommended) make a private workspace
python -m venv .venv && source .venv/bin/activate

# 2. install the tool
pip install -e .

# 3. check it works
plan --help
```

After this you have a command called **`plan`**. You only ever use four
versions of it.

---

## 2. The four commands

### `plan validate` — check a file before you trust it

Always run this first on a fresh export. It reads the file and tells you
what it found, **without writing anything**.

```
plan validate "C:\Exports\sales_week45.txt"
```

```
File          : sales_week45.txt
Encoding      : latin-1
Rows          : 4.312 (4.310 items parsed)
Weekly columns: 16 (W45 2025 → W8 2026)
Duplicates    : 2 (first kept, rest ignored)
Warning: Item 12345: ERP lead time '900D' (900 days) exceeds 120 days and was not used.
File looks good.
```

If it says the file looks wrong (no sales, missing columns, wrong
separator), stop and re-export — do not plan with a bad file.

### `plan run` — make the planning workbook

```
plan run "C:\Exports\sales_week45.txt" --out "C:\Planning"
```

This writes two files into the `--out` folder:

- `planning_<date>_<time>.xlsx` — the workbook (six tabs, explained below)
- `run_log.txt` — a plain list of everything the tool did to your data

Useful options (all optional):

| Option | What it does | Example |
|---|---|---|
| `--target-days N` | Days of stock you want to hold (default 40) | `--target-days 30` |
| `--order-freq N` | Days between purchase orders (default 14) | `--order-freq 7` |
| `--lead-time-override BRAND=DAYS` | Trust your own lead time over the ERP. Repeatable. | `--lead-time-override Ubiquiti=14` |
| `--brand X` | Plan only one brand | `--brand Ubiquiti` |
| `--group Y` | Plan only one item group | `--group CABLES` |
| `--out DIR` | Where to save the files | `--out "C:\Planning"` |

Example with several options:

```
plan run sales.txt --out C:\Planning --target-days 30 --order-freq 7 --lead-time-override Ubiquiti=14 --lead-time-override "China sea=60"
```

### `plan stinkers` — find problem stock

```
plan stinkers "C:\Exports\sales_week45.txt" --out "C:\Planning"
```

Writes `stinkers_<date>_<time>.xlsx` listing dead stock, ghost reorder
points, overstock, wrong reorder points and stockouts — each with a
concrete action list. Accepts `--brand` and `--group` to focus on one area.

### `plan item` — the full story for one item

```
plan item "C:\Exports\sales_week45.txt" EET-1002
```

```
EET-1002 — USB-C dock 90W
Brand DockIt | Vendor Generic Parts Co | Group CABLES

Classification : AX (A value, X variability), smooth demand, trend stable
Sales 16 weeks : ███████▇████████  total 1121 pcs, 16 active weeks, CV 0.02
Lead time      : 14 days (source: erp)
Stock          : 50 on hand, 0 on PO, 0 on SO → position 50, 5 days of cover
Reorder point  : model 146 vs ERP 150   |   Reorder qty: model 141 vs ERP 100
Urgency        : CRITICAL, order 96 pcs

Recommendation : Order 96 pcs NOW — current stock runs out before a new
                 delivery can arrive (14-day lead time).
```

---

## 3. What the planning workbook tabs mean

1. **Executive Summary** — the headline numbers: how many items, total stock
   value, total recommended purchase value, the urgency breakdown, and the
   ABC × XYZ matrix (importance vs. predictability).
2. **PO Recommendations** — everything you should order, most urgent first.
   **Red rows are CRITICAL** (will run out before a delivery can arrive),
   **orange rows are SOON**. The `PO qty` column is what to put on the order.
3. **Exceptions** — items the tool is unsure about or wants you to look at:
   dead stock, overstock, items needing human review, suspicious lead times,
   capped sales spikes, and reorder points that differ wildly from the ERP.
   Each row has a plain "What to do".
4. **vs Current ROP** — your current ERP reorder points next to the model's,
   sorted by money impact. This is the proof that the new numbers are better.
5. **ERP Upload** — three columns (Item No., Reorder Point, Reorder Qty.) for
   the items that qualify to be stocked. Import this straight into NAV/BC.
6. **Full Data** — every input column plus every calculation, for auditing.

### What "qualifies for stock" means

Only items with enough sales history, not blocked, and shown on the web get
a reorder point in the ERP Upload tab. Items that need a human decision (new
items, end-of-life, lumpy important items) go to the Exceptions tab instead
of being auto-stocked.

---

## 4. Troubleshooting — the five most common messages

1. **"…is missing the column(s) 'Vendor'…"**
   The export format changed its column headers. Compare the report's
   headers with the names in `config/default.yaml` and update that file (no
   programming needed — just the text in quotes).

2. **"…does not look like a semicolon-separated NAV/BC export…"**
   The file was saved with the wrong separator (commas or tabs). Re-export
   choosing `;` (semicolon) as the field separator.

3. **"Every item has zero sales in all 16 weeks."**
   Usually the wrong report or the wrong date range. Re-export the 16-week
   sales report and run `plan validate` again.

4. **"Item …: ERP lead time '900D' … was not used."**
   This is only a warning. The ERP lead time looked unrealistic, so the tool
   used your override (if any) or the 14-day default. Add a real value with
   `--lead-time-override BRAND=DAYS` or in `config/leadtime_overrides.yaml`.

5. **"Permission denied" / the workbook will not save**
   The previous workbook is still open in Excel, or the `--out` folder is
   read-only. Close the file in Excel (or pick a different `--out` folder)
   and run again.

Every run also writes `run_log.txt` next to the workbook. If anything looks
off, open that first — it lists skipped rows, duplicates, capped spikes and
lead-time overrides in plain language.

---

## 5. Settings you can change

- `config/default.yaml` — all the tunable numbers (target days, service
  levels per segment, the ERP column names). Change text here, not code.
- `config/leadtime_overrides.yaml` — your trusted lead times per brand,
  vendor or shipping lane, in days.
