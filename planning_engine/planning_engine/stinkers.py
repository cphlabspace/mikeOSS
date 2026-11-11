"""Inventory health / problem item ("stinker") analysis and workbook."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import PatternFill

from .ingest import euro
from .models import EngineConfig, SkuRecord
from .report import (BODY_FONT, HEADER_FILL, HEADER_FONT, TITLE_FONT,
                     rop_mismatch, write_table)

SEVERITY_FILLS = {
    "high": PatternFill("solid", fgColor="FFC7CE"),
    "medium": PatternFill("solid", fgColor="FFD699"),
    "low": PatternFill("solid", fgColor="FFF2CC"),
}

CATEGORIES = ["DEAD STOCK", "GHOST ROP", "EXCESS", "ROP WRONG", "STOCKOUT"]

ACTIONS = {
    "DEAD STOCK": [
        "Set the ERP reorder point and reorder quantity to 0 so nothing "
        "more comes in.",
        "Add the items to a clearance / B-stock list and price to move "
        "within 60 days.",
        "If an item is also blocked or end-of-life, propose scrapping at "
        "the next stock count.",
    ],
    "GHOST ROP": [
        "Set the ERP reorder point to 0 — the system keeps reordering "
        "items nobody buys.",
        "Check open purchase orders for these items and cancel what has "
        "not shipped.",
        "Ask sales whether any customer still expects availability before "
        "delisting.",
    ],
    "EXCESS": [
        "Pause reordering until stock is back under the target days "
        "of cover.",
        "Check if the excess came from a campaign buy or a customer "
        "forecast that did not materialise.",
        "Consider transferring stock to a faster-moving warehouse or a "
        "promotion.",
    ],
    "ROP WRONG": [
        "Compare the model reorder point with the ERP value in the "
        "'vs Current ROP' tab of the planning workbook.",
        "Upload corrected reorder points via the ERP Upload sheet after "
        "review.",
        "Investigate why the old value drifted (stale Excel formula, "
        "one-off campaign, SO99 leftovers).",
    ],
    "STOCKOUT": [
        "Raise a purchase order today — there are sales and no stock "
        "and nothing inbound.",
        "Check the vendor lead time and consider air freight for A items.",
        "Tell sales about the expected back-in-stock date so they can "
        "manage customers.",
    ],
}


def find_stinkers(records: list[SkuRecord], config: EngineConfig,
                  brand: Optional[str] = None,
                  group: Optional[str] = None) -> list[dict]:
    """Return one finding per (item, category)."""
    findings: list[dict] = []

    def matches(r: SkuRecord) -> bool:
        if brand and r.brand.strip().lower() != brand.strip().lower():
            return False
        if group and r.item_group.strip().lower() != group.strip().lower():
            return False
        return True

    def add(r: SkuRecord, category: str, severity: str, detail: str) -> None:
        findings.append({
            "category": category, "severity": severity, "record": r,
            "detail": detail})

    for r in records:
        if not matches(r):
            continue
        no_sales = r.total_sales_16w == 0

        if no_sales and r.physical_inventory > 0:
            add(r, "DEAD STOCK", "high",
                f"{euro(r.physical_inventory)} pcs (stock value {euro(r.stock_value)}) "
                f"with zero sales in 16 weeks.")
        if no_sales and r.current_rop > 0:
            add(r, "GHOST ROP", "high",
                f"ERP reorder point is {r.current_rop} but there is no "
                f"demand — the system will keep buying this.")
        if (not no_sales and not math.isinf(r.days_of_stock)
                and r.days_of_stock > config.stinker_excess_days):
            add(r, "EXCESS", "medium",
                f"About {euro(r.days_of_stock)} days of stock "
                f"(> {config.stinker_excess_days}).")
        if (not no_sales
                and rop_mismatch(r.current_rop, r.rop,
                                 config.rop_mismatch_factor)):
            add(r, "ROP WRONG", "medium",
                f"ERP reorder point {r.current_rop} vs model {r.rop} — more "
                f"than {config.rop_mismatch_factor:.0f}x apart.")
        if (not no_sales and r.physical_inventory <= 0
                and r.qty_on_purchase_order <= 0):
            add(r, "STOCKOUT", "high",
                f"Selling ({r.total_sales_16w} pcs in 16 weeks) with zero "
                f"stock and nothing on order.")
    return findings


DETAIL_HEADERS = ["Severity", "Category", "Item No.", "Description", "Brand",
                  "Item Group", "Physical stock", "Stock value",
                  "Sales 16w", "Days of stock", "Current ROP", "Model ROP",
                  "On PO", "Problem"]
DETAIL_FORMATS = [None, None, None, None, None, None, "qty", "cur", "qty",
                  "qty", "qty", "qty", "qty", None]


def write_stinker_workbook(findings: list[dict], config: EngineConfig,
                           out_dir: Path, source_name: str) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"stinkers_{datetime.now():%Y%m%d_%H%M%S}.xlsx"

    wb = Workbook()

    # --- Summary tab -------------------------------------------------------
    ws = wb.active
    ws.title = "Summary"
    ws.cell(row=1, column=1, value="Inventory Health — Problem Items"
            ).font = TITLE_FONT
    ws.cell(row=2, column=1, value=f"Source: {source_name}   "
            f"Run: {datetime.now():%Y-%m-%d %H:%M}").font = BODY_FONT
    headers = ["Category", "Items", "Stock value affected"]
    rows = []
    for cat in CATEGORIES:
        in_cat = [f for f in findings if f["category"] == cat]
        rows.append([cat, len(in_cat),
                     round(sum(f["record"].stock_value for f in in_cat), 2)])
    write_table(ws, headers, rows, [None, "qty", "cur"], start_row=4)
    ws.freeze_panes = "A5"

    # --- Detail tab, severity colour coded ----------------------------------
    severity_rank = {"high": 0, "medium": 1, "low": 2}
    ordered = sorted(findings, key=lambda f: (severity_rank[f["severity"]],
                                              f["category"],
                                              -f["record"].stock_value))
    detail_rows, fills = [], []
    for f in ordered:
        r = f["record"]
        detail_rows.append([
            f["severity"].upper(), f["category"], r.item_no, r.description,
            r.brand, r.item_group, r.physical_inventory,
            round(r.stock_value, 2), r.total_sales_16w,
            round(r.days_of_stock, 1)
            if not math.isinf(r.days_of_stock) else "∞",
            r.current_rop, r.rop, r.qty_on_purchase_order, f["detail"]])
        fills.append(SEVERITY_FILLS[f["severity"]])
    write_table(wb.create_sheet("Problem Items"), DETAIL_HEADERS, detail_rows,
                DETAIL_FORMATS, row_fills=fills)

    # --- Action list tab -----------------------------------------------------
    ws = wb.create_sheet("Action List")
    row = 1
    for cat in CATEGORIES:
        count = sum(1 for f in findings if f["category"] == cat)
        cell = ws.cell(row=row, column=1, value=f"{cat} ({count} items)")
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        ws.cell(row=row, column=2).fill = HEADER_FILL
        row += 1
        for step_no, step in enumerate(ACTIONS[cat], start=1):
            ws.cell(row=row, column=1, value=f"{step_no}.").font = BODY_FONT
            ws.cell(row=row, column=2, value=step).font = BODY_FONT
            row += 1
        row += 1
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 90

    wb.save(path)
    return path
