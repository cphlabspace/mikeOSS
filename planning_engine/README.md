# Reorder Planner

Turns the 16-week sales export from NAV / Business Central into reorder
points, reorder quantities and a list of what to order **today** — in your
browser. It also points out problem stock: dead items, reorder points on
items nobody buys, overstock and stockouts.

It replaces the old SO99 subscription and the 2015 Excel sheet. You do not
need to know anything about programming to use it.

![Overview](docs/overview.png)

---

## 1. Install (three steps, once)

You need Python 3.11 or newer. In a terminal, from this folder:

```
# 1. (recommended) make a private workspace
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate

# 2. install the planner
pip install -e .

# 3. start it
plan serve
```

Then open **http://localhost:8000** in your browser. Stop it with Ctrl+C.
Everything you upload and decide is kept in the `planning_data` folder, so
it is all still there next time you start.

---

## 2. Using the planner

**Upload.** Go to *Uploads & runs*, drop in the `.txt` export and press
*Plan this export*. The file is checked first; if something is wrong you get
a plain explanation (wrong separator, missing column, no sales) and nothing
is saved.

**Overview.** The headline numbers, how urgent the stock situation is, the
ABC × XYZ picture and purchase value per vendor. Everything is clickable and
takes you to the matching list.

**Purchase orders.** Every item below its reorder point, most urgent first.
*Order qty* brings the inventory position back up to the reorder point.

![Purchase orders](docs/purchase-orders.png)

**All items / Plan vs ERP.** Search, filter and sort every item. *Plan vs
ERP* shows the planned values next to what the ERP holds today, biggest
money impact first — these are the rows that go into the ERP upload.

**Select any row** to see the item's full story: the sales chart, stock
position, ERP vs model vs planned values, and *How this was calculated* —
every step, so you can check a number with a calculator.

![Item view](docs/item.png)
![How it was calculated](docs/item-calculation.png)

**Planner override.** Know something the sales history does not (a customer
project, a vendor minimum order)? Set your own reorder point and quantity
with a reason. The override is used for order quantities and the ERP upload,
stays in place for every later run until you remove it, and is recorded in
the activity log. The model's own value is always still shown next to it.

**Exceptions / Problem stock.** Items the model wants a person to look at,
and the stock that costs money — each with what to do about it.

**Plan again…** On *Uploads & runs* you can re-plan the same file with other
settings (for example ordering every 7 days instead of 14) as a separate run
and compare. A run's numbers never change afterwards, even if you change the
settings later.

**Downloads** (top right): the full Excel workbook, and the ERP upload file
(`Item No.;Reorder Point;Reorder Qty.`) ready for NAV/BC import.

---

## 3. Sharing it with the team

`plan serve` on its own only answers on your own computer. To let colleagues
use it from theirs, run it on a shared machine with sign-in switched on:

```
# one name:password pair per person, separated by commas
export PLAN_WEB_USERS="anna:choose-a-long-password,bo:another-long-password"
plan serve --host 0.0.0.0 --port 8000 --data-dir /srv/planner-data
```

- The planner **refuses** to listen on the network without sign-in, unless
  you add `--allow-anonymous` (only for a closed, trusted network).
- Sign-in uses the browser's standard login box. The activity log records
  who planned, overrode, changed or downloaded what.
- **Put it behind HTTPS.** Passwords travel with every request; ask IT to
  place the planner behind the company reverse proxy (TLS) before exposing
  it beyond one office network. `plan serve` itself speaks plain HTTP.
- Back up the data folder — it holds the uploads, overrides and the log.

---

## 4. How the numbers are worked out

Both formulas are the classic ones:

- **Reorder point** = expected demand during the lead time + safety stock
- **Reorder quantity** = daily demand × days between orders (it never
  depends on today's stock; what to order *now* is a separate number)

What differs is how "expected demand" and "safety stock" are estimated.
*Settings → Statistical model* lets you choose:

| | Statistical (default) | Classic |
|---|---|---|
| Steady / erratic items | Picks, per item, the simplest of three models that forecasts its history best: constant level (the plain average), exponential smoothing (reacts to a level shift), or damped trend (follows a real, statistically significant trend) | 16-week average |
| Safety stock | From the model's forecast error, accumulated over the lead time | From week-to-week sales variation × √lead time |
| Intermittent items | Croston's method with the Syntetos-Boylan correction; the reorder point is the stock level that covers lead-time demand at the target service level under a negative-binomial distribution | Croston's method with a normal-distribution safety stock |
| Lumpy items | Largest single week (A/B, needs review) or make-to-order (C) | same |

For an item with steady demand both give **exactly the same numbers**. They
differ where they should: a rising item is planned on where it is going, not
on a 16-week average that lags behind; a declining item stops being
over-stocked; slow, irregular items get a reorder point that respects how
skewed their demand really is.

**Lead-time uncertainty** (Settings, default off). Lead times are treated as
exact unless you enter how much they typically vary (20 % = "a 60-day lane
usually varies ± 12 days"). It adds safety stock, most on long sea lanes —
set it from measured supplier performance rather than a guess.

Service levels per ABC/XYZ class, the outlier cap and the ERP column names
are in `config/default.yaml`.

---

## 5. Command line (optional)

Everything is also available without the browser:

```
plan validate sales.txt                 # check a file, write nothing
plan run sales.txt --out C:\Planning    # write the Excel workbook + run_log.txt
plan stinkers sales.txt --out C:\Planning --brand Ubiquiti
plan item sales.txt EET-1011            # one item's story in the terminal
```

```
EET-1011 — USB-C cable 1m
Brand LinkMaster | Vendor Generic Parts Co | Group CABLES

Classification : BX (B value, X variability), smooth demand, trend rising
Sales 16 weeks : ▄▄▄▄▅▅▅▅▆▆▆▇▇▇██  total 797 pcs, 16 active weeks, CV 0.30
Lead time      : 14 days (source: erp)
Stock          : 500 on hand, 0 on PO, 0 on SO → position 500, 46 days of cover
Reorder point  : model 166 vs ERP 150   |   Reorder qty: model 153 vs ERP 100   (method: standard, model: damped_trend, confidence: normal)
Urgency        : ADEQUATE

Recommendation : Stock position is healthy — no action needed.
```

Options for `plan run`: `--target-days N`, `--order-freq N`,
`--lead-time-override BRAND=DAYS` (repeatable), `--brand X`, `--group Y`,
`--out DIR`.

### The workbook tabs

1. **Executive Summary** — counts, values, urgency, ABC × XYZ matrix.
2. **PO Recommendations** — what to order, most urgent first. Red rows are
   CRITICAL, orange rows are SOON.
3. **Exceptions** — items to look at, each with what to do.
4. **vs Current ROP** — ERP values next to the model, by money impact.
5. **ERP Upload** — Item No., Reorder Point, Reorder Qty. Import into NAV/BC.
6. **Full Data** — every input and every calculated field, for auditing.

---

## 6. Troubleshooting

1. **"…is missing the column(s) 'Vendor'…"**
   The export's column headers changed. Compare them with the names in
   `config/default.yaml` and update the text in quotes there.

2. **"…does not look like a semicolon-separated NAV/BC export…"**
   The file was saved with commas or tabs. Re-export with `;` as separator.

3. **"Every item has zero sales…" / "No items could be read…"**
   Usually the wrong report or date range. Re-export the 16-week sales report.

4. **"ERP lead time '900D' … was not used."**
   Only a note. The ERP value was unrealistic, so your override or the
   default was used. Add real lead times under *Settings → Lead times you
   trust more than the ERP*.

5. **The browser asks for a name and password / shows "Sign in to use the
   reorder planner."**
   Sign-in is on. Use the name and password your administrator set in
   `PLAN_WEB_USERS`.

6. **"Refusing to share the planner on '0.0.0.0' without sign-in"**
   You started it for the network without users. Set `PLAN_WEB_USERS` first
   (see section 3).

7. **The page will not load / "Could not reach the planning server"**
   The planner is not running. Start it again with `plan serve`; your data
   is still there.

8. **"Permission denied" when the command line writes a workbook**
   The previous workbook is open in Excel. Close it, or pick another `--out`.

---

## 7. For IT

- Python package, no database server: SQLite file + uploaded exports under
  `--data-dir`. It runs as a single process, sized for a planning team
  rather than hundreds of simultaneous users. Measured on one core: an
  8,000-item export plans in about 1.5 seconds, lists answer in
  milliseconds, and the full Excel export of that size takes about 10
  seconds. Concurrent load has not been benchmarked.
- Tests: `pip install -e ".[dev]" && pytest` (parsing, statistics with
  hand-calculated cases, API, security headers, sign-in).
- Design decisions and their reasons: [DECISIONS.md](DECISIONS.md).
