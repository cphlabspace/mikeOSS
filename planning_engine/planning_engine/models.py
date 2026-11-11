"""Pydantic models: engine configuration, SKU records and parse results."""

from __future__ import annotations

import enum
import math
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class Pattern(enum.StrEnum):
    SMOOTH = "smooth"
    ERRATIC = "erratic"
    INTERMITTENT = "intermittent"
    LUMPY = "lumpy"
    NO_DEMAND = "no_demand"


class Trend(enum.StrEnum):
    RISING = "rising"
    DECLINING = "declining"
    STABLE = "stable"
    NEW_ITEM = "new_item"
    END_OF_LIFE = "end_of_life"


class Gate(enum.StrEnum):
    STOCK = "stock"
    REVIEW = "review"
    NO_STOCK = "no_stock"


class Method(enum.StrEnum):
    STANDARD = "standard"
    CROSTON = "croston"
    MIN_MAX = "min_max"
    NONE = "none"


class Confidence(enum.StrEnum):
    NORMAL = "normal"
    LOW = "low"


class Urgency(enum.StrEnum):
    CRITICAL = "CRITICAL"
    SOON = "SOON"
    NEXT_CYCLE = "NEXT_CYCLE"
    ADEQUATE = "ADEQUATE"
    EXCESS = "EXCESS"
    DEAD = "DEAD"

    @property
    def sort_rank(self) -> int:
        order = [Urgency.CRITICAL, Urgency.SOON, Urgency.NEXT_CYCLE,
                 Urgency.ADEQUATE, Urgency.EXCESS, Urgency.DEAD]
        return order.index(self)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

class ServiceLevel(BaseModel):
    service_level: float
    z_score: float


DEFAULT_SERVICE_LEVELS = {
    "AX": ServiceLevel(service_level=0.990, z_score=2.33),
    "AY": ServiceLevel(service_level=0.980, z_score=2.05),
    "AZ": ServiceLevel(service_level=0.970, z_score=1.88),
    "BX": ServiceLevel(service_level=0.975, z_score=1.96),
    "BY": ServiceLevel(service_level=0.960, z_score=1.75),
    "BZ": ServiceLevel(service_level=0.950, z_score=1.65),
    "CX": ServiceLevel(service_level=0.950, z_score=1.65),
    "CY": ServiceLevel(service_level=0.930, z_score=1.48),
    "CZ": ServiceLevel(service_level=0.900, z_score=1.28),
}

DEFAULT_COLUMNS = {
    "item_no": "Item No.",
    "description": "Description",
    "vendor": "Vendor",
    "brand": "Brand",
    "item_group": "Item Group",
    "blocked": "Blocked",
    "show_on_web": "Show on Web",
    "physical_inventory": "Phys. inventory in total",
    "physical_inventory_30d": "Phys. inv. <=30 days",
    "available_inventory": "Available inventory",
    "neg_adjustment": "Neg. adj. (qty.)",
    "qty_on_sales_order": "Qty. on Salesorder",
    "qty_on_purchase_order": "Qty. on Purch.Order",
    "cost_price": "Cost price",
    "stock_value": "Stock Value",
    "current_rop": "Reorder point",
    "current_roq": "Reorder qty.",
    "lead_time": "Lead time",
    "campaign": "Campaign",
    "bom": "BOM",
    "requisition_method": "Requisition method",
}


class EngineConfig(BaseModel):
    target_stock_days: int = 40
    order_frequency_days: int = 14
    default_lead_time: int = 14
    max_erp_lead_time: int = 120
    outlier_cap_multiple: float = 3.0
    croston_alpha: float = 0.15
    abc_a_share: float = 0.80
    abc_b_share: float = 0.15
    rop_mismatch_factor: float = 5.0
    stinker_excess_days: int = 180
    # "statistical": forecast-based demand, forecast-error safety stock,
    # bias-corrected Croston + negative-binomial reorder points.
    # "classic": the original 16-week-average formulas.
    model_profile: Literal["statistical", "classic"] = "statistical"
    # Lead-time uncertainty as a coefficient of variation (std dev of the
    # lead time / lead time). 0 = lead times are treated as exact.
    lead_time_cv: float = 0.0
    service_levels: dict[str, ServiceLevel] = Field(
        default_factory=lambda: dict(DEFAULT_SERVICE_LEVELS))
    columns: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_COLUMNS))
    # Brand/vendor name (lower-cased on lookup) -> lead time in days.
    leadtime_overrides: dict[str, int] = Field(default_factory=dict)

    @field_validator("target_stock_days", "order_frequency_days",
                     "default_lead_time", "max_erp_lead_time")
    @classmethod
    def _positive_days(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("must be a positive number of days")
        return v

    @field_validator("lead_time_cv")
    @classmethod
    def _cv_range(cls, v: float) -> float:
        if not 0 <= v <= 1:
            raise ValueError("must be between 0 and 1")
        return v

    def z_for_segment(self, abc: str, xyz: str) -> float:
        return self.service_levels[f"{abc}{xyz}"].z_score

    def leadtime_override_for(self, brand: str, vendor: str) -> Optional[int]:
        """Brand match wins over vendor match; both case-insensitive."""
        table = {k.strip().lower(): v for k, v in self.leadtime_overrides.items()}
        for key in (brand, vendor):
            days = table.get(str(key).strip().lower())
            if days is not None:
                return int(days)
        return None


def _package_config_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "config"


def load_config(config_path: Optional[Path] = None,
                overrides_path: Optional[Path] = None) -> EngineConfig:
    """Load default.yaml + leadtime_overrides.yaml into an EngineConfig.

    Missing files fall back to built-in defaults so the tool still runs
    from a bare installation.
    """
    cfg_dir = _package_config_dir()
    config_path = config_path or cfg_dir / "default.yaml"
    overrides_path = overrides_path or cfg_dir / "leadtime_overrides.yaml"

    data: dict = {}
    if Path(config_path).exists():
        with open(config_path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}

    overrides: dict[str, int] = {}
    if Path(overrides_path).exists():
        with open(overrides_path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        overrides = {str(k): int(v) for k, v in raw.items()}

    data.setdefault("leadtime_overrides", {}).update(overrides)
    return EngineConfig(**data)


# ---------------------------------------------------------------------------
# SKU record
# ---------------------------------------------------------------------------

class SkuRecord(BaseModel):
    # ---- parsed input -----------------------------------------------------
    item_no: str
    description: str = ""
    vendor: str = ""
    brand: str = ""
    item_group: str = ""
    blocked: bool = False
    show_on_web: bool = True
    physical_inventory: int = 0
    physical_inventory_30d: int = 0
    available_inventory: int = 0
    neg_adjustment: int = 0
    qty_on_sales_order: int = 0
    qty_on_purchase_order: int = 0
    cost_price: float = 0.0
    stock_value: float = 0.0
    current_rop: int = 0
    current_roq: int = 0
    lead_time_raw: str = ""
    campaign: str = ""
    bom: str = ""
    requisition_method: str = ""
    # Chronological (file column order), oldest first.
    week_labels: list[str] = Field(default_factory=list)
    weekly_sales_raw: list[int] = Field(default_factory=list)

    # ---- lead time resolution --------------------------------------------
    lead_time_days: int = 14
    lead_time_source: str = "default"     # override | erp | default
    lead_time_flagged: bool = False       # ERP value exceeded max_erp_lead_time

    # ---- classification ----------------------------------------------------
    weekly_sales_capped: list[int] = Field(default_factory=list)
    outlier_capped: bool = False
    capped_weeks: list[str] = Field(default_factory=list)
    total_sales_16w: int = 0
    revenue_16w: float = 0.0
    active_weeks: int = 0
    cv: Optional[float] = None
    abc: str = "C"
    xyz: str = "Z"
    pattern: Pattern = Pattern.NO_DEMAND
    trend: Trend = Trend.STABLE
    is_npi: bool = False
    zero_cost: bool = False

    # ---- reorder -----------------------------------------------------------
    gate: Gate = Gate.NO_STOCK
    gate_reason: str = ""
    method: Method = Method.NONE
    confidence: Confidence = Confidence.NORMAL
    daily_rate: float = 0.0
    daily_std: float = 0.0
    safety_stock: float = 0.0
    rop: Optional[int] = None
    roq: Optional[int] = None
    review_note: str = ""
    # How the numbers were produced (for the audit trail / explanations).
    forecast_model: str = ""        # mean | ses | damped_trend | croston | sba
    distribution: str = ""          # normal | negative_binomial | poisson
    forecast_alpha: Optional[float] = None
    ltd_mean: float = 0.0           # expected demand over the lead time
    ltd_std: float = 0.0            # its standard deviation
    service_level: Optional[float] = None

    # ---- urgency / position -----------------------------------------------
    inventory_position: int = 0
    days_of_stock: float = math.inf
    po_qty: int = 0
    po_value: float = 0.0
    urgency: Optional[Urgency] = None
    negative_inventory: bool = False

    @property
    def segment(self) -> str:
        return f"{self.abc}{self.xyz}"


class ParseResult(BaseModel):
    records: list[SkuRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    skipped_rows: list[str] = Field(default_factory=list)
    duplicates: list[str] = Field(default_factory=list)
    encoding: str = "utf-8"
    week_labels: list[str] = Field(default_factory=list)
    row_count: int = 0
