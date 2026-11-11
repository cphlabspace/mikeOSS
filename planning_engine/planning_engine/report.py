"""Stage 3: Excel workbook generation (openpyxl) and the run log."""

from __future__ import annotations

import math
from copy import copy
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .ingest import euro
from .models import (EngineConfig, Gate, ParseResult, SkuRecord, Urgency)

HEADER_FILL = PatternFill("solid", fgColor="1B4F72")
HEADER_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Arial", size=10)
TITLE_FONT = Font(name="Arial", size=14, bold=True, color="1B4F72")
CRITICAL_FILL = PatternFill("solid", fgColor="FFC7CE")
SOON_FILL = PatternFill("solid", fgColor="FFD699")
QTY_FMT = "#,##0"
CUR_FMT = "#,##0.00"


# ---------------------------------------------------------------------------
# Styling helpers (shared with stinkers.py)
# ---------------------------------------------------------------------------

def _cell_value(value):
    """openpyxl cannot store inf/nan; show infinite days of stock as a dash."""
    if isinstance(value, float) and (math.isinf(value) or math.isnan(value)):
        return "∞"
    return value


def write_table(ws: Worksheet, headers: Sequence[str], rows: Sequence[Sequence],
                formats: Optional[Sequence[Optional[str]]] = None,
                row_fills: Optional[Sequence[Optional[PatternFill]]] = None,
                start_row: int = 1, styled: bool = True) -> None:
    """Write one table with the standard formatting.

    formats: per-column None | 'qty' | 'cur'. styled=False produces the
    bare ERP-upload style (header text only, no fills/fonts/filters).
    """
    formats = formats or [None] * len(headers)
    for c, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c, value=header)
        if styled:
            cell.font = HEADER_FONT
            cell.fill = HEADER_FILL
            cell.alignment = Alignment(vertical="center")

    # Resolving a style is the slow part of openpyxl, and a sheet only has
    # a handful of distinct (number format, row fill) combinations — build
    # each once and stamp it onto the remaining cells.
    styles: dict[tuple, object] = {}
    for r, row in enumerate(rows, start=start_row + 1):
        fill = row_fills[r - start_row - 1] if row_fills else None
        for c, value in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=_cell_value(value))
            if cell.data_type == "f":
                # Text from the ERP that happens to start with "=" must
                # stay text, never become a live formula in the workbook.
                cell.data_type = "s"
            if not styled:
                continue
            numeric = isinstance(value, (int, float))
            fmt = formats[c - 1] if numeric else None
            key = (fmt, id(fill))
            cached = styles.get(key)
            if cached is not None:
                cell._style = copy(cached)
                continue
            cell.font = BODY_FONT
            if fill is not None:
                cell.fill = fill
            if fmt == "qty":
                cell.number_format = QTY_FMT
            elif fmt == "cur":
                cell.number_format = CUR_FMT
            styles[key] = copy(cell._style)

    if styled:
        last_col = get_column_letter(len(headers))
        last_row = start_row + len(rows)
        ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
        ws.auto_filter.ref = f"A{start_row}:{last_col}{max(last_row, start_row)}"
        _autosize(ws, headers, rows)


def _autosize(ws: Worksheet, headers: Sequence[str],
              rows: Sequence[Sequence]) -> None:
    for c, header in enumerate(headers, start=1):
        width = len(str(header))
        for row in rows[:200]:  # sampling keeps big sheets fast
            if c <= len(row):
                width = max(width, len(str(row[c - 1])))
        ws.column_dimensions[get_column_letter(c)].width = min(width + 2, 50)


# ---------------------------------------------------------------------------
# Tab builders
# ---------------------------------------------------------------------------

def _summary_tab(ws: Worksheet, records: list[SkuRecord],
                 config: EngineConfig, source_name: str) -> None:
    ws.cell(row=1, column=1, value="Inventory Planning — Executive Summary"
            ).font = TITLE_FONT
    ws.cell(row=2, column=1, value=f"Source: {source_name}   "
            f"Run: {datetime.now():%Y-%m-%d %H:%M}").font = BODY_FONT

    def block(row: int, title: str, pairs: list[tuple[str, object, str]]) -> int:
        cell = ws.cell(row=row, column=1, value=title)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        ws.cell(row=row, column=2).fill = HEADER_FILL
        for label, value, fmt in pairs:
            row += 1
            ws.cell(row=row, column=1, value=label).font = BODY_FONT
            c = ws.cell(row=row, column=2, value=_cell_value(value))
            c.font = BODY_FONT
            c.number_format = CUR_FMT if fmt == "cur" else QTY_FMT
        return row + 2

    gates = {g: [r for r in records if r.gate == g] for g in Gate}
    row = block(4, "Portfolio", [
        ("Total SKUs", len(records), "qty"),
        ("Qualified for stock", len(gates[Gate.STOCK]), "qty"),
        ("Needs review", len(gates[Gate.REVIEW]), "qty"),
        ("No stock", len(gates[Gate.NO_STOCK]), "qty"),
        ("Total inventory value", sum(r.stock_value for r in records), "cur"),
        ("Recommended PO value", sum(r.po_value for r in records), "cur"),
        ("Items to order now", sum(1 for r in records if r.po_qty > 0), "qty"),
    ])

    row = block(row, "Urgency", [
        (u.value, sum(1 for r in records if r.urgency == u), "qty")
        for u in Urgency])

    cell = ws.cell(row=row, column=1, value="ABC × XYZ matrix (SKU count | stock value)")
    cell.font = HEADER_FONT
    cell.fill = HEADER_FILL
    for c in range(2, 5):
        ws.cell(row=row, column=c).fill = HEADER_FILL
    for c, xyz in enumerate("XYZ", start=2):
        h = ws.cell(row=row + 1, column=c, value=xyz)
        h.font = Font(name="Arial", size=10, bold=True)
    for r, abc in enumerate("ABC", start=row + 2):
        ws.cell(row=r, column=1, value=abc).font = Font(
            name="Arial", size=10, bold=True)
        for c, xyz in enumerate("XYZ", start=2):
            seg = [x for x in records if x.abc == abc and x.xyz == xyz]
            value = sum(x.stock_value for x in seg)
            cell = ws.cell(row=r, column=c,
                           value=f"{len(seg)} | {euro(value)}")
            cell.font = BODY_FONT
            cell.alignment = Alignment(horizontal="center")

    ws.column_dimensions["A"].width = 42
    for letter in "BCD":
        ws.column_dimensions[letter].width = 18
    ws.freeze_panes = "A2"


PO_HEADERS = ["Urgency", "Item No.", "Description", "Vendor", "Brand",
              "Segment", "Pattern", "Trend", "Physical stock", "On PO",
              "On SO", "Days of stock", "ROP", "ROQ", "PO qty", "PO value",
              "Method", "Confidence"]
PO_FORMATS = [None, None, None, None, None, None, None, None,
              "qty", "qty", "qty", "qty", "qty", "qty", "qty", "cur",
              None, None]


def _po_rows(records: list[SkuRecord]) -> tuple[list[list], list]:
    items = [r for r in records if r.po_qty > 0]
    items.sort(key=lambda r: (r.urgency.sort_rank if r.urgency else 9,
                              -r.po_value))
    rows, fills = [], []
    for r in items:
        rows.append([
            r.urgency.value if r.urgency else "", r.item_no, r.description,
            r.vendor, r.brand, r.segment, r.pattern.value, r.trend.value,
            r.physical_inventory, r.qty_on_purchase_order,
            r.qty_on_sales_order, round(r.days_of_stock, 1), r.rop, r.roq,
            r.po_qty, round(r.po_value, 2), r.method.value,
            r.confidence.value])
        if r.urgency == Urgency.CRITICAL:
            fills.append(CRITICAL_FILL)
        elif r.urgency == Urgency.SOON:
            fills.append(SOON_FILL)
        else:
            fills.append(None)
    return rows, fills


def rop_mismatch(erp_rop: int, model_rop: Optional[int], factor: float) -> bool:
    """Model vs ERP reorder point differing by more than `factor` in
    either direction. A zero on one side counts as a mismatch when the
    other side is at least `factor` units."""
    if model_rop is None:
        return False
    a, b = erp_rop, model_rop
    if a <= 0 and b <= 0:
        return False
    if a <= 0 or b <= 0:
        return max(a, b) >= factor
    return max(a, b) / min(a, b) > factor


def exception_rows(records: list[SkuRecord], config: EngineConfig) -> list[list]:
    """One row per item per problem, in plain language."""
    rows: list[list] = []

    def add(r: SkuRecord, category: str, reason: str) -> None:
        rows.append([category, r.item_no, r.description, r.brand, r.vendor,
                     r.physical_inventory, round(r.stock_value, 2),
                     round(r.days_of_stock, 1)
                     if not math.isinf(r.days_of_stock) else "∞",
                     r.current_rop, r.rop, reason])

    for r in records:
        if r.urgency == Urgency.DEAD:
            add(r, "Dead stock",
                f"{r.physical_inventory} pcs on the shelf but no sales in "
                f"16 weeks. Consider clearance and set ROP to 0.")
        if r.urgency == Urgency.EXCESS:
            add(r, "Excess stock",
                f"About {euro(r.days_of_stock)} days of stock — more than "
                f"twice the {config.target_stock_days}-day target. Pause "
                f"reordering.")
        if r.gate == Gate.REVIEW:
            add(r, "Needs review", r.gate_reason + (" " + r.review_note
                                                    if r.review_note else ""))
        if r.confidence.value == "low":
            add(r, "Low confidence",
                f"Only {r.active_weeks} weeks with sales — the intermittent-"
                f"demand estimate is uncertain. Sanity-check the ROP.")
        if r.lead_time_flagged:
            add(r, "Lead time suspect",
                f"ERP lead time '{r.lead_time_raw}' is longer than "
                f"{config.max_erp_lead_time} days and was ignored "
                f"({r.lead_time_days} days used instead).")
        if r.outlier_capped:
            add(r, "Outlier capped",
                f"Unusually large week(s) {', '.join(r.capped_weeks)} were "
                f"capped before calculating, so one spike does not inflate "
                f"the reorder point.")
        if rop_mismatch(r.current_rop, r.rop, config.rop_mismatch_factor):
            add(r, "ROP mismatch",
                f"ERP reorder point is {r.current_rop} but the model says "
                f"{r.rop} — more than {config.rop_mismatch_factor:.0f}x "
                f"apart. Check before uploading.")
        if r.zero_cost and r.total_sales_16w > 0:
            add(r, "Zero cost price",
                "Cost price is 0 or blank, so revenue (and ABC class) "
                "cannot be trusted. Fix the cost price in the ERP.")
        if r.negative_inventory:
            add(r, "Negative inventory",
                f"Physical inventory is {r.physical_inventory} — NAV "
                f"bookings are out of sync. Treated as 0 for planning.")
        if r.is_npi:
            add(r, "New item (NPI)",
                f"Less than 8 weeks of sales history. Sales-order backlog "
                f"({r.qty_on_sales_order} pcs) is the better demand signal.")
    return rows


EXC_HEADERS = ["Category", "Item No.", "Description", "Brand", "Vendor",
               "Physical stock", "Stock value", "Days of stock",
               "Current ROP", "Model ROP", "What to do"]
EXC_FORMATS = [None, None, None, None, None, "qty", "cur", "qty",
               "qty", "qty", None]


def _vs_current_rows(records: list[SkuRecord]) -> list[list]:
    rows = []
    for r in records:
        if r.rop is None:
            continue
        d_rop = r.rop - r.current_rop
        d_roq = (r.roq or 0) - r.current_roq
        impact = abs(d_rop) * r.cost_price
        rows.append([r.item_no, r.description, r.brand, r.segment,
                     r.pattern.value, r.current_rop, r.rop, d_rop,
                     r.current_roq, r.roq, d_roq, round(r.cost_price, 2),
                     round(impact, 2),
                     "yes" if rop_mismatch(r.current_rop, r.rop, 5.0) else ""])
    rows.sort(key=lambda row: -row[12])
    return rows


VS_HEADERS = ["Item No.", "Description", "Brand", "Segment", "Pattern",
              "Current ROP", "Model ROP", "Δ ROP", "Current ROQ", "Model ROQ",
              "Δ ROQ", "Cost price", "Value impact", "Mismatch >5x"]
VS_FORMATS = [None, None, None, None, None, "qty", "qty", "qty", "qty",
              "qty", "qty", "cur", "cur", None]


def full_data_headers(week_labels: list[str]) -> list[str]:
    return (["Item No.", "Description", "Vendor", "Brand", "Item Group",
             "Blocked", "Show on Web", "Phys. inventory", "Phys. inv. <=30d",
             "Available inventory", "Neg. adj.", "Qty. on SO", "Qty. on PO",
             "Cost price", "Stock value", "Current ROP", "Current ROQ",
             "Lead time (ERP)", "Lead time used", "Lead time source"]
            + [f"Sale {w}" for w in week_labels]
            + ["Total 16w", "Active weeks", "Revenue 16w", "CV", "ABC", "XYZ",
               "Segment", "Pattern", "Trend", "Outlier capped", "Capped weeks",
               "Gate", "Gate reason", "Method", "Confidence", "Daily rate",
               "Safety stock", "ROP", "ROQ", "Inventory position",
               "Days of stock", "PO qty", "PO value", "Urgency", "NPI",
               "Zero cost", "Negative inventory", "Forecast model",
               "Demand distribution", "Lead-time demand",
               "Lead-time demand std"])


def full_data_row(r: SkuRecord) -> list:
    return ([r.item_no, r.description, r.vendor, r.brand, r.item_group,
             "yes" if r.blocked else "no", "yes" if r.show_on_web else "no",
             r.physical_inventory, r.physical_inventory_30d,
             r.available_inventory, r.neg_adjustment, r.qty_on_sales_order,
             r.qty_on_purchase_order, r.cost_price, r.stock_value,
             r.current_rop, r.current_roq, r.lead_time_raw, r.lead_time_days,
             r.lead_time_source]
            + list(r.weekly_sales_raw)
            + [r.total_sales_16w, r.active_weeks, round(r.revenue_16w, 2),
               round(r.cv, 2) if r.cv is not None else "",
               r.abc, r.xyz, r.segment, r.pattern.value, r.trend.value,
               "yes" if r.outlier_capped else "no",
               ", ".join(r.capped_weeks), r.gate.value, r.gate_reason,
               r.method.value, r.confidence.value, round(r.daily_rate, 3),
               round(r.safety_stock, 1), r.rop, r.roq, r.inventory_position,
               round(r.days_of_stock, 1)
               if not math.isinf(r.days_of_stock) else "∞",
               r.po_qty, round(r.po_value, 2),
               r.urgency.value if r.urgency else "",
               "yes" if r.is_npi else "no",
               "yes" if r.zero_cost else "no",
               "yes" if r.negative_inventory else "no",
               r.forecast_model, r.distribution, round(r.ltd_mean, 1),
               round(r.ltd_std, 1)])


def _full_data_formats(week_count: int) -> list:
    return ([None] * 7 + ["qty"] * 6 + ["cur", "cur", "qty", "qty",
             None, "qty", None]
            + ["qty"] * week_count
            + ["qty", "qty", "cur", None, None, None, None, None, None,
               None, None, None, None, None, None, None, None, "qty", "qty",
               "qty", "qty", "qty", "cur", None, None, None, None,
               None, None, "qty", "qty"])


# ---------------------------------------------------------------------------
# Workbook + run log
# ---------------------------------------------------------------------------

def write_workbook(parse_result: ParseResult, config: EngineConfig,
                   out_dir: Path, source_name: str,
                   erp_rows: Optional[Sequence[Sequence]] = None) -> Path:
    """Write the six-tab planning workbook; returns its path.

    erp_rows, when given, replaces the ERP Upload rows (Item No., ROP,
    ROQ). The web app uses it to export planner-approved overrides.
    """
    records = parse_result.records
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"planning_{datetime.now():%Y%m%d_%H%M%S}.xlsx"

    wb = Workbook()

    ws = wb.active
    ws.title = "Executive Summary"
    _summary_tab(ws, records, config, source_name)

    rows, fills = _po_rows(records)
    write_table(wb.create_sheet("PO Recommendations"), PO_HEADERS, rows,
                PO_FORMATS, row_fills=fills)

    write_table(wb.create_sheet("Exceptions"), EXC_HEADERS,
                exception_rows(records, config), EXC_FORMATS)

    write_table(wb.create_sheet("vs Current ROP"), VS_HEADERS,
                _vs_current_rows(records), VS_FORMATS)

    upload = (list(erp_rows) if erp_rows is not None else
              [[r.item_no, r.rop, r.roq] for r in records
               if r.gate == Gate.STOCK and r.rop is not None])
    write_table(wb.create_sheet("ERP Upload"),
                ["Item No.", "Reorder Point", "Reorder Qty."],
                upload, styled=False)

    week_labels = parse_result.week_labels
    write_table(wb.create_sheet("Full Data"), full_data_headers(week_labels),
                [full_data_row(r) for r in records],
                _full_data_formats(len(week_labels)))

    wb.save(path)
    return path


def write_run_log(parse_result: ParseResult, config: EngineConfig,
                  out_dir: Path, source_name: str) -> Path:
    """run_log.txt next to the workbook: everything a buyer might ask
    'what did the tool do to my data?' about."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "run_log.txt"

    capped = [r for r in parse_result.records if r.outlier_capped]
    overridden = [r for r in parse_result.records
                  if r.lead_time_source == "override"]

    lines = [
        f"Planning engine run log — {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"Source file: {source_name}",
        f"File encoding: {parse_result.encoding}",
        f"Rows in file: {parse_result.row_count}",
        f"Items parsed: {len(parse_result.records)}",
        "",
        f"Parse warnings ({len(parse_result.warnings)}):",
        *([f"  - {w}" for w in parse_result.warnings] or ["  (none)"]),
        "",
        f"Skipped rows ({len(parse_result.skipped_rows)}):",
        *([f"  - {s}" for s in parse_result.skipped_rows] or ["  (none)"]),
        "",
        f"Duplicate items ({len(parse_result.duplicates)}):",
        *([f"  - {d}" for d in parse_result.duplicates] or ["  (none)"]),
        "",
        f"Outlier-capped items ({len(capped)}):",
        *([f"  - {r.item_no}: weeks {', '.join(r.capped_weeks)} capped"
           for r in capped] or ["  (none)"]),
        "",
        f"Lead-time overrides applied ({len(overridden)}):",
        *([f"  - {r.item_no} ({r.brand or r.vendor}): {r.lead_time_days} days"
           for r in overridden] or ["  (none)"]),
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
