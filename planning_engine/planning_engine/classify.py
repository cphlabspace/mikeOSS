"""Stage 1: demand classification (ABC, XYZ, pattern, trend, outliers)."""

from __future__ import annotations

import math
import statistics
from typing import Optional, Sequence

from .models import EngineConfig, Pattern, SkuRecord, Trend


# ---------------------------------------------------------------------------
# Series statistics
# ---------------------------------------------------------------------------

def coefficient_of_variation(series: Sequence[float]) -> Optional[float]:
    """Sample CV of the weekly series; None when the mean is zero."""
    if not series:
        return None
    mean = statistics.fmean(series)
    if mean == 0:
        return None
    std = statistics.stdev(series) if len(series) > 1 else 0.0
    return std / mean


def cap_outliers(record: SkuRecord, config: EngineConfig) -> None:
    """Cap weeks above outlier_cap_multiple x median of non-zero weeks.

    Both series are stored: raw for the audit trail, capped for every
    downstream statistic. The cap is rounded up so capping never
    understates demand more than necessary.
    """
    raw = record.weekly_sales_raw
    nonzero = [v for v in raw if v > 0]
    if len(nonzero) < 2:
        record.weekly_sales_capped = list(raw)
        return

    cap = math.ceil(config.outlier_cap_multiple * statistics.median(nonzero))
    capped = [min(v, cap) for v in raw]
    record.weekly_sales_capped = capped
    if capped != raw:
        record.outlier_capped = True
        record.capped_weeks = [
            label for label, r, c in zip(record.week_labels, raw, capped)
            if c < r]


# ---------------------------------------------------------------------------
# Per-SKU classification
# ---------------------------------------------------------------------------

def classify_variability(record: SkuRecord) -> str:
    """XYZ on the capped series. Fewer than 3 active weeks (or an
    undefined CV) is always Z."""
    if record.active_weeks < 3 or record.cv is None:
        return "Z"
    if record.cv <= 0.5:
        return "X"
    if record.cv <= 1.0:
        return "Y"
    return "Z"


def classify_pattern(record: SkuRecord) -> Pattern:
    """Demand pattern per the spec table, evaluated on the capped series.

    Lumpy is checked first because its CV clause overlaps erratic;
    routing overlapping items to min-max + review is the safer choice.
    """
    series = record.weekly_sales_capped
    if record.active_weeks == 0:
        return Pattern.NO_DEMAND

    cv = record.cv if record.cv is not None else math.inf
    mean = statistics.fmean(series)
    spiky = mean > 0 and max(series) > 5 * mean

    if record.active_weeks < 4 or (cv > 1.0 and spiky):
        return Pattern.LUMPY
    if record.active_weeks >= 12:
        return Pattern.SMOOTH if cv <= 0.5 else Pattern.ERRATIC
    return Pattern.INTERMITTENT  # 4-11 active weeks


def classify_trend(record: SkuRecord) -> Trend:
    """First 8 weeks vs last 8 weeks of the capped series."""
    series = record.weekly_sales_capped
    half = len(series) // 2
    prior = sum(series[:half])
    recent = sum(series[half:])

    if prior == 0 and recent > 0:
        return Trend.NEW_ITEM
    if prior > 0 and recent == 0:
        return Trend.END_OF_LIFE
    if prior == 0 and recent == 0:
        return Trend.STABLE
    if recent >= 1.2 * prior:
        return Trend.RISING
    if recent <= 0.8 * prior:
        return Trend.DECLINING
    return Trend.STABLE


def assign_abc(records: list[SkuRecord], config: EngineConfig) -> None:
    """Cumulative Pareto on 16-week revenue.

    An item is classed by its cumulative share BEFORE adding itself, so
    the item that straddles a boundary gets the higher class and the top
    item is always A. Zero-revenue items are always C.
    """
    ranked = sorted(records, key=lambda r: r.revenue_16w, reverse=True)
    total = sum(r.revenue_16w for r in ranked)
    a_cut = config.abc_a_share
    b_cut = config.abc_a_share + config.abc_b_share

    cumulative = 0.0
    for rec in ranked:
        if rec.revenue_16w <= 0 or total <= 0:
            rec.abc = "C"
            continue
        share_before = cumulative / total
        if share_before < a_cut:
            rec.abc = "A"
        elif share_before < b_cut:
            rec.abc = "B"
        else:
            rec.abc = "C"
        cumulative += rec.revenue_16w


def classify_records(records: list[SkuRecord], config: EngineConfig) -> None:
    """Run the full Stage 1 classification, mutating the records."""
    for rec in records:
        cap_outliers(rec, config)
        series = rec.weekly_sales_capped
        rec.total_sales_16w = sum(series)
        rec.active_weeks = sum(1 for v in series if v > 0)
        rec.zero_cost = rec.cost_price <= 0
        rec.revenue_16w = (0.0 if rec.zero_cost
                           else rec.total_sales_16w * rec.cost_price)
        rec.cv = coefficient_of_variation(series)
        rec.xyz = classify_variability(rec)
        rec.pattern = classify_pattern(rec)
        rec.trend = classify_trend(rec)
        # NPI: no sales in the first half of the window, demand only
        # recently. Sales-order backlog is the better demand signal.
        rec.is_npi = rec.trend == Trend.NEW_ITEM

    assign_abc(records, config)
