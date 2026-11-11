"""Parsing of NAV/BC semicolon-delimited exports.

Everything fragile about the input lives here: encoding detection,
European number formats, lead-time codes, header mapping and row-level
error reporting. Column names are config-driven (config/default.yaml)
so ERP report drift is fixed in config, not code.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Optional

from .models import EngineConfig, ParseResult, SkuRecord

WEEK_COL_RE = re.compile(r"^Sale\s+(\d{1,2})\s+(\d{4})$")
EXPECTED_WEEK_COLS = 16

TRUTHY = {"yes", "ja", "true", "1", "y", "x"}


class IngestError(Exception):
    """Raised with a human-readable sentence; the CLI prints it verbatim."""


# ---------------------------------------------------------------------------
# Value parsers (see README: two different European number rules)
# ---------------------------------------------------------------------------

def parse_euro_int(val) -> int:
    """Quantity columns: dot is a thousands separator ONLY for d.ddd groups.

    '2.424' -> 2424, '80' -> 80, '12.345.678' -> 12345678, '' -> 0.
    These columns never contain real decimals.
    """
    s = str(val).strip()
    if re.match(r"^\d{1,3}(\.\d{3})+$", s):
        return int(s.replace(".", ""))
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return 0


def parse_euro_decimal(val) -> float:
    """Money columns: dot = thousands, comma = decimal. '1.086,15' -> 1086.15."""
    s = str(val).strip()
    if not s:
        return 0.0
    try:
        return float(s.replace(".", "").replace(",", "."))
    except (ValueError, TypeError):
        return 0.0


def parse_leadtime(val) -> Optional[int]:
    """'10D' -> 10 days, '2M' -> 60 days, 'U' (unknown) -> None."""
    s = str(val).strip()
    if s.endswith("D"):
        try:
            return int(s[:-1])
        except ValueError:
            return None
    if s.endswith("M"):
        try:
            return int(s[:-1]) * 30
        except ValueError:
            return None
    if s.endswith("U"):
        return None
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return None


def parse_bool(val) -> bool:
    return str(val).strip().lower() in TRUTHY


def euro(n: float) -> str:
    """Whole number with European thousands dots: 3877.4 -> '3.877'.

    Every number written into a sentence for a buyer goes through this,
    so text never disagrees with the (European) data it sits next to.
    """
    return f"{n:,.0f}".replace(",", ".")


def _euro_row_no(n: int) -> str:
    """Row numbers in messages use the same thousands style as the data."""
    return euro(n)


class _BadCell(Exception):
    def __init__(self, column: str, value: str):
        self.column = column
        self.value = value


def _int_cell(row: dict, column: str) -> int:
    """Strict integer cell: blank -> 0, unparseable non-blank -> _BadCell.

    parse_euro_int silently returns 0 on garbage, which would hide
    corruption; at row level we want the row skipped and logged instead.
    """
    raw = str(row.get(column, "")).strip()
    if raw == "":
        return 0
    if re.match(r"^\d{1,3}(\.\d{3})+$", raw):
        return int(raw.replace(".", ""))
    try:
        f = float(raw)
    except (ValueError, TypeError):
        raise _BadCell(column, raw)
    if f != int(f):
        raise _BadCell(column, raw)
    return int(f)


# ---------------------------------------------------------------------------
# File reading
# ---------------------------------------------------------------------------

def read_text(path: Path) -> tuple[str, str]:
    """Read the file, trying UTF-8 first and falling back to Latin-1.

    Returns (text, encoding_used). Danish characters in descriptions
    commonly arrive as Latin-1.
    """
    raw = Path(path).read_bytes()
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


# ---------------------------------------------------------------------------
# Export parsing
# ---------------------------------------------------------------------------

def parse_export(path: Path, config: EngineConfig) -> ParseResult:
    """Parse a full NAV/BC export into SkuRecords.

    Raises IngestError with a human sentence when the file is unusable
    (missing, empty, wrong delimiter, missing headers). Row-level problems
    are logged as warnings/skips, never as exceptions.
    """
    path = Path(path)
    if not path.exists():
        raise IngestError(
            f"Could not find the file '{path}'. Check the path and try again.")

    text, encoding = read_text(path)
    if not text.strip():
        raise IngestError(
            f"The file '{path.name}' is empty. Export the report from "
            f"NAV/BC again and retry.")

    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    headers = reader.fieldnames or []
    if len(headers) <= 1:
        raise IngestError(
            f"The file '{path.name}' does not look like a semicolon-separated "
            f"NAV/BC export (only {len(headers)} column found). Make sure you "
            f"exported the report with ';' as the separator.")

    headers = [h.strip() for h in headers]

    # Weekly sales columns: keep FILE ORDER, never sort by week number —
    # the 16 weeks span a year boundary (e.g. Sale 45 2025 ... Sale 8 2026).
    week_cols = [h for h in headers if WEEK_COL_RE.match(h)]
    week_labels = [WEEK_COL_RE.match(h).expand(r"W\1 \2") for h in week_cols]

    result = ParseResult(encoding=encoding, week_labels=week_labels)

    if not week_cols:
        raise IngestError(
            f"No weekly sales columns found in '{path.name}'. Expected 16 "
            f"columns named like 'Sale 45 2025'. This may be the wrong file "
            f"or the wrong export report.")
    if len(week_cols) != EXPECTED_WEEK_COLS:
        result.warnings.append(
            f"Expected {EXPECTED_WEEK_COLS} weekly sales columns but found "
            f"{len(week_cols)}. Calculations will use the "
            f"{len(week_cols)} weeks present.")

    missing = [name for field, name in config.columns.items()
               if name not in headers]
    if missing:
        cols = "', '".join(missing)
        raise IngestError(
            f"The file '{path.name}' is missing the column(s) '{cols}'. "
            f"The export format may have changed — compare the report "
            f"headers with the names in config/default.yaml.")

    col = config.columns  # canonical field -> header name
    int_fields = ["physical_inventory", "physical_inventory_30d",
                  "available_inventory", "neg_adjustment",
                  "qty_on_sales_order", "qty_on_purchase_order",
                  "current_rop", "current_roq"]

    seen: set[str] = set()
    for line_no, row in enumerate(reader, start=2):  # line 1 is the header
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items()
               if k is not None}
        result.row_count += 1
        rn = _euro_row_no(line_no)

        item_no = row.get(col["item_no"], "").strip()
        if not item_no:
            result.skipped_rows.append(
                f"Row {rn}: no Item No. — row skipped and logged.")
            continue
        if item_no in seen:
            result.duplicates.append(
                f"Row {rn}: duplicate Item No. '{item_no}' — first "
                f"occurrence kept, this row skipped.")
            continue

        try:
            ints = {f: _int_cell(row, col[f]) for f in int_fields}
            weekly = [_int_cell(row, w) for w in week_cols]
        except _BadCell as bad:
            result.skipped_rows.append(
                f"Row {rn}: could not read '{bad.column}' value "
                f"'{bad.value}' — quantity columns should be whole numbers. "
                f"Row skipped and logged.")
            continue

        record = SkuRecord(
            item_no=item_no,
            description=row.get(col["description"], ""),
            vendor=row.get(col["vendor"], ""),
            brand=row.get(col["brand"], ""),
            item_group=row.get(col["item_group"], ""),
            blocked=parse_bool(row.get(col["blocked"], "")),
            show_on_web=parse_bool(row.get(col["show_on_web"], "")),
            cost_price=parse_euro_decimal(row.get(col["cost_price"], "")),
            stock_value=parse_euro_decimal(row.get(col["stock_value"], "")),
            lead_time_raw=row.get(col["lead_time"], ""),
            campaign=row.get(col["campaign"], ""),
            bom=row.get(col["bom"], ""),
            requisition_method=row.get(col["requisition_method"], ""),
            week_labels=week_labels,
            weekly_sales_raw=weekly,
            **ints,
        )
        resolve_lead_time(record, config, result.warnings)
        seen.add(item_no)
        result.records.append(record)

    return result


def resolve_lead_time(record: SkuRecord, config: EngineConfig,
                      warnings: Optional[list[str]] = None) -> None:
    """Three-layer lead time resolution.

    1. brand/vendor override from leadtime_overrides.yaml,
    2. parsed ERP value if plausible (<= max_erp_lead_time),
    3. default_lead_time from config.
    ERP values above the cap are flagged for the Exceptions report.
    """
    override = config.leadtime_override_for(record.brand, record.vendor)
    erp_days = parse_leadtime(record.lead_time_raw)

    if erp_days is not None and erp_days > config.max_erp_lead_time:
        record.lead_time_flagged = True
        if warnings is not None:
            warnings.append(
                f"Item {record.item_no}: ERP lead time "
                f"'{record.lead_time_raw}' ({erp_days} days) exceeds "
                f"{config.max_erp_lead_time} days and was not used.")

    if override is not None:
        record.lead_time_days = override
        record.lead_time_source = "override"
    elif erp_days is not None and 0 < erp_days <= config.max_erp_lead_time:
        record.lead_time_days = erp_days
        record.lead_time_source = "erp"
    else:
        record.lead_time_days = config.default_lead_time
        record.lead_time_source = "default"
