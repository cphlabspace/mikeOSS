"""Service layer between the HTTP API and the planning engine.

A *run* is an uploaded export plus the frozen configuration it was
planned with. Results are recomputed deterministically from those two
and cached in memory; planner overrides are layered on top at read time
so an override is visible in every run immediately.
"""

from __future__ import annotations

import csv
import io
import math
import shutil
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError as PydanticValidationError

from .. import run_pipeline
from ..ingest import IngestError, euro, parse_export
from ..models import (EngineConfig, Gate, Method, ParseResult, SkuRecord,
                      Urgency, load_config)
from ..report import exception_rows, rop_mismatch, write_workbook
from ..stinkers import (ACTIONS, CATEGORIES, find_stinkers,
                        write_stinker_workbook)
from .store import Store

TUNABLE_INT = ("target_stock_days", "order_frequency_days",
               "default_lead_time", "max_erp_lead_time")
TUNABLE = TUNABLE_INT + ("outlier_cap_multiple", "lead_time_cv",
                         "model_profile")
MODEL_PROFILES = ("statistical", "classic")
MODEL_NAMES = {
    "mean": "Constant level (16-week average)",
    "ses": "Exponential smoothing",
    "damped_trend": "Damped trend (Holt)",
    "croston": "Croston's method",
    "sba": "Croston with Syntetos-Boylan correction",
}
DISTRIBUTION_NAMES = {
    "normal": "normal", "negative_binomial": "negative binomial",
    "poisson": "Poisson",
}
PARAM_LABELS = {
    "target_stock_days": "Target stock days",
    "order_frequency_days": "Order frequency",
    "default_lead_time": "Default lead time",
    "max_erp_lead_time": "Longest ERP lead time to trust",
    "outlier_cap_multiple": "Outlier cap",
}
MAX_CACHED_RUNS = 6
MAX_NOTES = 100
FLAGS = ("capped", "npi", "overridden", "mismatch", "low_confidence",
         "lead_time_flagged", "zero_cost", "negative_inventory")
ENUM_FILTERS = ("urgency", "gate", "abc", "xyz", "segment", "pattern",
                "trend", "method")
TEXT_FILTERS = ("brand", "vendor", "item_group")


class UserError(Exception):
    """A problem the user can fix; the message is shown verbatim."""


class NotFound(Exception):
    pass


@dataclass
class Computed:
    result: ParseResult
    config: EngineConfig


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _check_params(data: dict) -> None:
    for key in TUNABLE_INT:
        value = data.get(key)
        if not isinstance(value, int) or isinstance(value, bool) \
                or not 1 <= value <= 730:
            raise UserError(
                f"{PARAM_LABELS[key]} must be a whole number of days "
                f"between 1 and 730.")
    cap = data.get("outlier_cap_multiple")
    if not isinstance(cap, (int, float)) or isinstance(cap, bool) \
            or not 1 <= cap <= 100:
        raise UserError("Outlier cap must be a number between 1 and 100 "
                        "(3 means: cap weeks above 3x the typical week).")
    cv = data.get("lead_time_cv")
    if not isinstance(cv, (int, float)) or isinstance(cv, bool) \
            or not 0 <= cv <= 1:
        raise UserError("Lead-time uncertainty must be between 0 and 100 %.")
    if data.get("model_profile") not in MODEL_PROFILES:
        raise UserError("Model must be 'statistical' or 'classic'.")
    for name, days in (data.get("leadtime_overrides") or {}).items():
        if not str(name).strip():
            raise UserError("A lead-time override is missing its brand or "
                            "vendor name.")
        if not isinstance(days, int) or isinstance(days, bool) \
                or not 1 <= days <= 365:
            raise UserError(
                f"Lead time for '{name}' must be a whole number of days "
                f"between 1 and 365.")


def build_config(store: Store, params: Optional[dict] = None) -> EngineConfig:
    """YAML defaults <- saved settings <- per-run parameters."""
    data = load_config().model_dump()
    saved = store.get_setting("planning", {}) or {}
    for key in TUNABLE:
        if key in saved:
            data[key] = saved[key]
    if "leadtime_overrides" in saved:
        data["leadtime_overrides"] = saved["leadtime_overrides"]
    for key, value in (params or {}).items():
        if key in TUNABLE and value is not None:
            data[key] = value
    _check_params(data)
    try:
        return EngineConfig(**data)
    except PydanticValidationError as exc:
        first = exc.errors()[0]
        raise UserError(f"Setting '{first['loc'][0]}' is not valid: "
                        f"{first['msg']}.") from None


def settings_payload(store: Store) -> dict:
    config = build_config(store)
    return {
        **{k: getattr(config, k) for k in TUNABLE},
        "leadtime_overrides": dict(sorted(config.leadtime_overrides.items(),
                                          key=lambda kv: kv[0].lower())),
        "service_levels": {
            seg: {"service_level": sl.service_level, "z_score": sl.z_score}
            for seg, sl in config.service_levels.items()},
        "croston_alpha": config.croston_alpha,
        "rop_mismatch_factor": config.rop_mismatch_factor,
        "stinker_excess_days": config.stinker_excess_days,
    }


def save_settings(store: Store, payload: dict) -> dict:
    data = {k: payload.get(k) for k in TUNABLE}
    raw = payload.get("leadtime_overrides") or {}
    if not isinstance(raw, dict):
        raise UserError("Lead-time overrides must be a list of name/days.")
    data["leadtime_overrides"] = {str(k).strip(): v for k, v in raw.items()}
    _check_params(data)
    store.set_setting("planning", data)
    return settings_payload(store)


# ---------------------------------------------------------------------------
# Row building
# ---------------------------------------------------------------------------

def _finite(value: float) -> Optional[float]:
    return None if math.isinf(value) or math.isnan(value) else value


def build_row(r: SkuRecord, override: Optional[dict],
              config: EngineConfig) -> dict:
    """Flatten a record for the UI, applying the planner override if any.

    "Planned" ROP/ROQ is what will be uploaded to the ERP: the override
    when one exists, otherwise the model value for stock-qualified items.
    Review / no-stock items have no planned value until a planner sets one.
    """
    if override:
        planned_rop, planned_roq = override["rop"], override["roq"]
    elif r.gate == Gate.STOCK and r.rop is not None:
        planned_rop, planned_roq = r.rop, r.roq
    else:
        planned_rop = planned_roq = None

    po_qty = (max(0, planned_rop - r.inventory_position)
              if planned_rop is not None else 0)
    rop_delta = (planned_rop - r.current_rop
                 if planned_rop is not None else None)
    roq_delta = (planned_roq - r.current_roq
                 if planned_roq is not None else None)
    urgency = r.urgency or Urgency.ADEQUATE

    return {
        "item_no": r.item_no, "description": r.description,
        "vendor": r.vendor, "brand": r.brand, "item_group": r.item_group,
        "blocked": r.blocked, "show_on_web": r.show_on_web,
        "physical_inventory": r.physical_inventory,
        "qty_on_purchase_order": r.qty_on_purchase_order,
        "qty_on_sales_order": r.qty_on_sales_order,
        "cost_price": r.cost_price, "stock_value": r.stock_value,
        "current_rop": r.current_rop, "current_roq": r.current_roq,
        "lead_time_days": r.lead_time_days,
        "lead_time_source": r.lead_time_source,
        "lead_time_raw": r.lead_time_raw,
        "weekly": r.weekly_sales_capped,
        "total_sales_16w": r.total_sales_16w,
        "active_weeks": r.active_weeks,
        "cv": round(r.cv, 3) if r.cv is not None else None,
        "abc": r.abc, "xyz": r.xyz, "segment": r.segment,
        "pattern": r.pattern.value, "trend": r.trend.value,
        "gate": r.gate.value, "gate_reason": r.gate_reason,
        "method": r.method.value, "confidence": r.confidence.value,
        "forecast_model": r.forecast_model,
        "daily_rate": round(r.daily_rate, 4),
        "safety_stock": round(r.safety_stock, 2),
        "model_rop": r.rop, "model_roq": r.roq,
        "planned_rop": planned_rop, "planned_roq": planned_roq,
        "overridden": bool(override),
        "inventory_position": r.inventory_position,
        "days_of_stock": (round(d, 1)
                          if (d := _finite(r.days_of_stock)) is not None
                          else None),
        "po_qty": po_qty, "po_value": round(po_qty * r.cost_price, 2),
        "urgency": urgency.value, "urgency_rank": urgency.sort_rank,
        "rop_delta": rop_delta, "roq_delta": roq_delta,
        "value_impact": (round(abs(rop_delta) * r.cost_price, 2)
                         if rop_delta is not None else None),
        "mismatch": rop_mismatch(r.current_rop, planned_rop,
                                 config.rop_mismatch_factor),
        "capped": r.outlier_capped, "npi": r.is_npi,
        "low_confidence": r.confidence.value == "low",
        "lead_time_flagged": r.lead_time_flagged,
        "zero_cost": r.zero_cost and r.total_sales_16w > 0,
        "negative_inventory": r.negative_inventory,
    }


def recommendation(row: dict) -> str:
    """One sentence a buyer can act on."""
    if row["planned_rop"] is None:
        if row["gate"] == "review":
            return f"Needs a human decision: {row['gate_reason']}"
        return f"Do not stock this item. {row['gate_reason']}"
    urgency, qty = row["urgency"], row["po_qty"]
    if urgency == "DEAD":
        return ("No sales in 16 weeks but stock on the shelf — set the "
                "reorder point to 0 and add to the clearance list.")
    if qty > 0 and urgency == "CRITICAL":
        return (f"Order {qty} pcs now — current stock runs out before a new "
                f"delivery can arrive ({row['lead_time_days']}-day lead "
                f"time).")
    if qty > 0 and urgency == "SOON":
        return f"Order {qty} pcs with the next purchase run."
    if qty > 0:
        return f"Plan {qty} pcs for an upcoming purchase cycle."
    if urgency == "EXCESS":
        return (f"About {euro(row['days_of_stock'])} days of stock — pause "
                f"reordering until it normalises.")
    return "Stock position is healthy — no action needed."


def explain(r: SkuRecord, row: dict, config: EngineConfig) -> list[dict]:
    """Show the working, so a planner can check any number by hand."""
    steps: list[dict] = []

    def add(label: str, value: str, formula: str = "") -> None:
        steps.append({"label": label, "value": value, "formula": formula})

    lead = r.lead_time_days
    if r.method in (Method.STANDARD, Method.CROSTON):
        level = config.service_levels[r.segment]
        model = MODEL_NAMES.get(r.forecast_model, r.forecast_model)
        if r.forecast_alpha is not None:
            model += f", α = {r.forecast_alpha:g}"
        add("Demand model", model,
            "chosen per item: the simplest model that forecasts this "
            "item's history best"
            if config.model_profile == "statistical" and
            r.method == Method.STANDARD else
            f"{r.active_weeks} of {len(r.weekly_sales_capped)} weeks had "
            f"sales" if r.method == Method.CROSTON else
            f"{r.total_sales_16w} pcs over "
            f"{len(r.weekly_sales_capped)} weeks")
        add("Expected daily demand", f"{r.daily_rate:.3f} pcs/day",
            f"{r.ltd_mean:.1f} pcs expected over the {lead}-day lead time")
        uncertainty = ("forecast error accumulated over the lead time"
                       if r.forecast_model in ("ses", "damped_trend") else
                       "weekly sales variation accumulated over the lead "
                       "time")
        if config.lead_time_cv > 0:
            uncertainty += (f", plus ±{config.lead_time_cv:.0%} lead-time "
                            f"uncertainty")
        add("Lead-time demand uncertainty", f"± {r.ltd_std:.2f} pcs",
            uncertainty)
        if r.distribution == "normal":
            add("Service level", f"{level.service_level:.1%}",
                f"segment {r.segment} → safety factor z = {level.z_score}")
            add("Safety stock", f"{r.safety_stock:.1f} pcs",
                f"{level.z_score} × {r.ltd_std:.2f}")
            add("Model reorder point", f"{r.rop} pcs",
                f"round up ({r.ltd_mean:.1f} + {r.safety_stock:.1f})")
        else:
            add("Service level", f"{level.service_level:.1%}",
                f"segment {r.segment}")
            add("Model reorder point", f"{r.rop} pcs",
                f"smallest stock that covers lead-time demand "
                f"{level.service_level:.1%} of the time under a "
                f"{DISTRIBUTION_NAMES.get(r.distribution, r.distribution)} "
                f"distribution")
            add("Safety stock", f"{r.safety_stock:.1f} pcs",
                f"reorder point {r.rop} − expected {r.ltd_mean:.1f}")
        add("Model reorder quantity", f"{r.roq} pcs",
            f"round up ({r.daily_rate:.3f} × "
            f"{config.order_frequency_days} days between orders)")
    elif r.method == Method.MIN_MAX:
        if r.rop:
            add("Model reorder point (min-max)", f"{r.rop} pcs",
                "largest single week of sales, before outlier capping")
        else:
            add("Model reorder point (min-max)", "0 pcs",
                "lumpy C item — make to order")
    else:
        add("No model reorder point", "—", r.gate_reason)

    if row["overridden"]:
        add("Planner override", f"ROP {row['planned_rop']} / "
            f"ROQ {row['planned_roq']}", "replaces the model values")
    add("Inventory position", f"{r.inventory_position} pcs",
        f"{r.physical_inventory} on hand + {r.qty_on_purchase_order} on "
        f"purchase order − {r.qty_on_sales_order} on sales order")
    if row["planned_rop"] is not None:
        add("Order now", f"{row['po_qty']} pcs",
            f"planned reorder point {row['planned_rop']} − inventory "
            f"position {r.inventory_position}, never below 0")
    return steps


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PlanningService:
    def __init__(self, store: Store):
        self.store = store
        self._lock = threading.RLock()
        self._computed: OrderedDict[str, Computed] = OrderedDict()
        self._rows: dict[str, tuple[int, list[dict]]] = {}

    # -- runs --------------------------------------------------------------

    def _compute(self, input_path: Path, config: EngineConfig) -> Computed:
        result = parse_export(input_path, config)
        if not result.records:
            raise UserError(
                "No items could be read from this file — it is probably not "
                "a NAV/BC 16-week sales export.")
        run_pipeline(result.records, config)
        return Computed(result=result, config=config)

    def _remember(self, run_id: str, computed: Computed) -> None:
        with self._lock:
            self._computed[run_id] = computed
            self._computed.move_to_end(run_id)
            while len(self._computed) > MAX_CACHED_RUNS:
                old, _ = self._computed.popitem(last=False)
                self._rows.pop(old, None)

    def create_run(self, data: bytes, filename: str, user: str,
                   params: Optional[dict] = None, label: str = "") -> dict:
        config = build_config(self.store, params)
        run_id = self.store.new_run_id()
        run_dir = self.store.run_dir(run_id)
        run_dir.mkdir(parents=True)
        try:
            self.store.input_path(run_id).write_bytes(data)
            computed = self._compute(self.store.input_path(run_id), config)
        except Exception:
            shutil.rmtree(run_dir, ignore_errors=True)
            raise
        self._remember(run_id, computed)
        snapshot = self._snapshot(self._build_rows(computed))
        run = self.store.add_run(
            run_id, user=user, filename=Path(filename).name[:200] or "export",
            label=label.strip()[:120], config_json=config.model_dump_json(),
            summary=snapshot)
        self.store.audit(user, "run.created",
                         f"{run['filename']} → {snapshot['total']} items")
        return run

    def recalculate(self, run_id: str, user: str, params: dict,
                    label: str = "") -> dict:
        """What-if: plan the same export again with different parameters."""
        source = self._run_or_404(run_id)
        data = self.store.input_path(run_id).read_bytes()
        return self.create_run(data, source["filename"], user, params,
                               label or "What-if")

    def delete_run(self, run_id: str, user: str) -> None:
        run = self._run_or_404(run_id)
        self.store.delete_run(run_id)
        with self._lock:
            self._computed.pop(run_id, None)
            self._rows.pop(run_id, None)
        self.store.audit(user, "run.deleted", run["filename"])

    def _run_or_404(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run is None:
            raise NotFound(f"Planning run '{run_id}' no longer exists.")
        return run

    def computed(self, run_id: str) -> Computed:
        with self._lock:
            hit = self._computed.get(run_id)
            if hit is not None:
                self._computed.move_to_end(run_id)
                return hit
        run = self._run_or_404(run_id)
        config = EngineConfig(**run["config"])
        computed = self._compute(self.store.input_path(run_id), config)
        self._remember(run_id, computed)
        return computed

    def _build_rows(self, computed: Computed) -> list[dict]:
        overrides = self.store.overrides()
        return [build_row(r, overrides.get(r.item_no), computed.config)
                for r in computed.result.records]

    def rows(self, run_id: str) -> list[dict]:
        computed = self.computed(run_id)
        version = self.store.overrides_version
        with self._lock:
            hit = self._rows.get(run_id)
            if hit and hit[0] == version:
                return hit[1]
        rows = self._build_rows(computed)
        with self._lock:
            self._rows[run_id] = (version, rows)
        return rows

    # -- summaries ---------------------------------------------------------

    @staticmethod
    def _snapshot(rows: list[dict]) -> dict:
        return {
            "total": len(rows),
            "stock": sum(1 for r in rows if r["gate"] == "stock"),
            "po_items": sum(1 for r in rows if r["po_qty"] > 0),
            "po_value": round(sum(r["po_value"] for r in rows), 2),
            "critical": sum(1 for r in rows
                            if r["po_qty"] > 0 and r["urgency"] == "CRITICAL"),
        }

    def summary(self, run_id: str) -> dict:
        run = self._run_or_404(run_id)
        computed = self.computed(run_id)
        rows = self.rows(run_id)
        result, config = computed.result, computed.config

        urgency = []
        for u in Urgency:
            subset = [r for r in rows if r["urgency"] == u.value]
            urgency.append({
                "urgency": u.value, "count": len(subset),
                "stock_value": round(sum(r["stock_value"] for r in subset), 2),
                "po_value": round(sum(r["po_value"] for r in subset), 2)})

        matrix = []
        for abc in "ABC":
            for xyz in "XYZ":
                subset = [r for r in rows
                          if r["abc"] == abc and r["xyz"] == xyz]
                matrix.append({
                    "abc": abc, "xyz": xyz, "count": len(subset),
                    "stock_value": round(
                        sum(r["stock_value"] for r in subset), 2)})

        vendors: dict[str, dict] = {}
        for r in rows:
            if r["po_qty"] > 0:
                v = vendors.setdefault(r["vendor"] or "(no vendor)", {
                    "vendor": r["vendor"] or "(no vendor)", "items": 0,
                    "po_value": 0.0, "critical": 0})
                v["items"] += 1
                v["po_value"] += r["po_value"]
                v["critical"] += r["urgency"] == "CRITICAL"
        top_vendors = sorted(vendors.values(),
                             key=lambda v: -v["po_value"])[:8]
        for v in top_vendors:
            v["po_value"] = round(v["po_value"], 2)

        exceptions = exception_rows(result.records, config)
        return {
            "run": {k: run[k] for k in ("id", "created_at", "created_by",
                                         "filename", "label")},
            "params": {k: getattr(config, k) for k in TUNABLE},
            "counts": {
                **self._snapshot(rows),
                "review": sum(1 for r in rows if r["gate"] == "review"),
                "no_stock": sum(1 for r in rows if r["gate"] == "no_stock"),
                "overridden": sum(1 for r in rows if r["overridden"]),
                "erp_upload": sum(1 for r in rows
                                  if r["planned_rop"] is not None),
                "exceptions": len(exceptions),
                "mismatch": sum(1 for r in rows if r["mismatch"]),
            },
            "inventory_value": round(sum(r["stock_value"] for r in rows), 2),
            "urgency": urgency,
            "matrix": matrix,
            "top_vendors": top_vendors,
            "parse": {
                "encoding": result.encoding, "row_count": result.row_count,
                "items": len(result.records),
                "week_labels": result.week_labels,
                # Lists are capped for the UI; the counts are exact and
                # the full list is in the exported workbook's run log.
                "warnings": result.warnings[:MAX_NOTES],
                "skipped_rows": result.skipped_rows[:MAX_NOTES],
                "duplicates": result.duplicates[:MAX_NOTES],
                "warning_count": len(result.warnings),
                "skipped_count": len(result.skipped_rows),
                "duplicate_count": len(result.duplicates),
                "capped_items": sum(1 for r in rows if r["capped"]),
                "leadtime_overridden": sum(
                    1 for r in rows if r["lead_time_source"] == "override"),
            },
        }

    def facets(self, run_id: str) -> dict:
        rows = self.rows(run_id)

        def distinct(key: str) -> list[str]:
            return sorted({r[key] for r in rows if r[key]}, key=str.lower)
        return {"brand": distinct("brand"), "vendor": distinct("vendor"),
                "item_group": distinct("item_group")}

    # -- item lists ----------------------------------------------------------

    def filter_rows(self, run_id: str, filters: dict) -> list[dict]:
        rows = self.rows(run_id)
        view = filters.get("view") or "all"
        if view == "po":
            rows = [r for r in rows if r["po_qty"] > 0]
        elif view == "compare":
            rows = [r for r in rows if r["planned_rop"] is not None]
        elif view == "erp":
            rows = [r for r in rows if r["planned_rop"] is not None]

        for key in ENUM_FILTERS:
            if wanted := filters.get(key):
                allowed = {v.strip() for v in wanted.split(",") if v.strip()}
                rows = [r for r in rows if r[key] in allowed]
        for key in TEXT_FILTERS:
            if wanted := filters.get(key):
                rows = [r for r in rows
                        if r[key].strip().lower() == wanted.strip().lower()]
        if flag := filters.get("flag"):
            if flag not in FLAGS:
                raise UserError(f"Unknown filter '{flag}'.")
            rows = [r for r in rows if r[flag]]
        if q := (filters.get("q") or "").strip().lower():
            rows = [r for r in rows
                    if q in r["item_no"].lower()
                    or q in r["description"].lower()
                    or q in r["brand"].lower() or q in r["vendor"].lower()]

        sort = filters.get("sort")
        descending = filters.get("dir") == "desc"
        if not sort:
            if view == "po":
                return sorted(rows, key=lambda r: (r["urgency_rank"],
                                                   -r["po_value"]))
            if view == "compare":
                return sorted(rows, key=lambda r: -(r["value_impact"] or 0))
            return sorted(rows, key=lambda r: r["item_no"])
        if rows and sort not in rows[0]:
            raise UserError(f"Cannot sort by '{sort}'.")

        def key(r: dict):
            v = r[sort]
            if isinstance(v, str):
                return v.lower()
            return v
        present = [r for r in rows if r[sort] is not None]
        missing = [r for r in rows if r[sort] is None]
        present.sort(key=key, reverse=descending)
        return present + missing  # blanks always last

    def items_page(self, run_id: str, filters: dict, page: int,
                   size: int) -> dict:
        rows = self.filter_rows(run_id, filters)
        size = max(1, min(size, 500))
        pages = max(1, math.ceil(len(rows) / size))
        page = max(1, min(page, pages))
        start = (page - 1) * size
        return {
            "total": len(rows), "page": page, "pages": pages, "size": size,
            "totals": {
                "po_value": round(sum(r["po_value"] for r in rows), 2),
                "po_qty": sum(r["po_qty"] for r in rows),
                "stock_value": round(sum(r["stock_value"] for r in rows), 2),
                "value_impact": round(
                    sum(r["value_impact"] or 0 for r in rows), 2),
            },
            "rows": rows[start:start + size],
        }

    def item_detail(self, run_id: str, item_no: str) -> dict:
        computed = self.computed(run_id)
        record = next((r for r in computed.result.records
                       if r.item_no.lower() == item_no.lower()), None)
        if record is None:
            raise NotFound(f"Item '{item_no}' is not in this planning run.")
        row = next(r for r in self.rows(run_id)
                   if r["item_no"] == record.item_no)
        override = self.store.overrides().get(record.item_no)
        issues = [{"category": e[0], "reason": e[-1]}
                  for e in exception_rows([record], computed.config)]
        return {
            **row,
            "week_labels": record.week_labels,
            "weekly_raw": record.weekly_sales_raw,
            "capped_weeks": record.capped_weeks,
            "physical_inventory_30d": record.physical_inventory_30d,
            "available_inventory": record.available_inventory,
            "requisition_method": record.requisition_method,
            "campaign": record.campaign, "bom": record.bom,
            "review_note": record.review_note,
            "recommendation": recommendation(row),
            "explain": explain(record, row, computed.config),
            "issues": issues,
            "override": override,
            "order_frequency_days": computed.config.order_frequency_days,
            "target_stock_days": computed.config.target_stock_days,
        }

    # -- overrides -----------------------------------------------------------

    def set_override(self, run_id: str, item_no: str, rop: Any, roq: Any,
                     note: str, user: str) -> dict:
        detail = self.item_detail(run_id, item_no)  # 404s on unknown item
        for name, value in (("Reorder point", rop), ("Reorder quantity", roq)):
            if not isinstance(value, int) or isinstance(value, bool) \
                    or not 0 <= value <= 10_000_000:
                raise UserError(f"{name} must be a whole number of 0 or more.")
        self.store.set_override(detail["item_no"], rop, roq,
                                (note or "").strip()[:500], user)
        self.store.audit(user, "override.set",
                         f"{detail['item_no']}: ROP {rop}, ROQ {roq}"
                         + (f" — {note.strip()[:200]}" if note else ""))
        return self.item_detail(run_id, item_no)

    def clear_override(self, run_id: str, item_no: str, user: str) -> dict:
        detail = self.item_detail(run_id, item_no)
        if self.store.clear_override(detail["item_no"]):
            self.store.audit(user, "override.cleared", detail["item_no"])
        return self.item_detail(run_id, item_no)

    # -- exceptions / problem stock ---------------------------------------------

    def exceptions(self, run_id: str) -> dict:
        computed = self.computed(run_id)
        raw = exception_rows(computed.result.records, computed.config)
        rows = [{"category": e[0], "item_no": e[1], "description": e[2],
                 "brand": e[3], "vendor": e[4], "physical_inventory": e[5],
                 "stock_value": e[6], "reason": e[10]} for e in raw]
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["category"]] = counts.get(r["category"], 0) + 1
        return {"rows": rows,
                "categories": [{"category": c, "count": n}
                               for c, n in sorted(counts.items())]}

    def problems(self, run_id: str, brand: Optional[str] = None,
                 group: Optional[str] = None) -> dict:
        computed = self.computed(run_id)
        findings = find_stinkers(computed.result.records, computed.config,
                                 brand=brand or None, group=group or None)
        rows = []
        for f in findings:
            r = f["record"]
            rows.append({
                "category": f["category"], "severity": f["severity"],
                "item_no": r.item_no, "description": r.description,
                "brand": r.brand, "item_group": r.item_group,
                "physical_inventory": r.physical_inventory,
                "stock_value": round(r.stock_value, 2),
                "total_sales_16w": r.total_sales_16w,
                "days_of_stock": _finite(r.days_of_stock),
                "current_rop": r.current_rop, "model_rop": r.rop,
                "detail": f["detail"]})
        rank = {"high": 0, "medium": 1, "low": 2}
        rows.sort(key=lambda x: (rank[x["severity"]], x["category"],
                                 -x["stock_value"]))
        summary = []
        for cat in CATEGORIES:
            subset = [x for x in rows if x["category"] == cat]
            summary.append({
                "category": cat, "count": len(subset),
                "stock_value": round(sum(x["stock_value"] for x in subset), 2),
                "actions": ACTIONS[cat]})
        return {"rows": rows, "summary": summary}

    # -- exports -------------------------------------------------------------

    def erp_rows(self, run_id: str) -> list[list]:
        return [[r["item_no"], r["planned_rop"], r["planned_roq"]]
                for r in self.rows(run_id) if r["planned_rop"] is not None]

    def export_workbook(self, run_id: str) -> tuple[str, bytes]:
        run = self._run_or_404(run_id)
        computed = self.computed(run_id)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_workbook(computed.result, computed.config, Path(tmp),
                                  run["filename"],
                                  erp_rows=self.erp_rows(run_id))
            return path.name, path.read_bytes()

    def export_problem_workbook(self, run_id: str) -> tuple[str, bytes]:
        run = self._run_or_404(run_id)
        computed = self.computed(run_id)
        findings = find_stinkers(computed.result.records, computed.config)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_stinker_workbook(findings, computed.config,
                                          Path(tmp), run["filename"])
            return path.name, path.read_bytes()

    def export_erp_csv(self, run_id: str) -> bytes:
        return _csv_bytes(["Item No.", "Reorder Point", "Reorder Qty."],
                          self.erp_rows(run_id))

    def export_items_csv(self, run_id: str, filters: dict) -> bytes:
        overrides = self.store.overrides()
        header = ["Item No.", "Description", "Vendor", "Brand", "Item Group",
                  "Segment", "Pattern", "Trend", "Urgency", "Physical stock",
                  "On PO", "On SO", "Days of stock", "Lead time (days)",
                  "Current ROP", "Model ROP", "Planned ROP", "Current ROQ",
                  "Model ROQ", "Planned ROQ", "PO qty", "PO value",
                  "Cost price", "Method", "Confidence", "Stock decision",
                  "Override note"]
        body = [[
            r["item_no"], r["description"], r["vendor"], r["brand"],
            r["item_group"], r["segment"], r["pattern"], r["trend"],
            r["urgency"], r["physical_inventory"],
            r["qty_on_purchase_order"], r["qty_on_sales_order"],
            r["days_of_stock"], r["lead_time_days"], r["current_rop"],
            r["model_rop"], r["planned_rop"], r["current_roq"],
            r["model_roq"], r["planned_roq"], r["po_qty"], r["po_value"],
            r["cost_price"], r["method"], r["confidence"], r["gate"],
            (overrides.get(r["item_no"]) or {}).get("note", "")]
            for r in self.filter_rows(run_id, filters)]
        return _csv_bytes(header, body)


def _csv_cell(value: Any) -> str:
    """European-Excel friendly cell; neutralises spreadsheet formulas."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.2f}".replace(".", ",")
    text = str(value)
    if not isinstance(value, int) and text[:1] in ("=", "+", "-", "@"):
        text = "'" + text
    return text


def _csv_bytes(header: list[str], rows: list[list]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(v) for v in row])
    return buffer.getvalue().encode("utf-8-sig")  # BOM: Excel reads æøå
