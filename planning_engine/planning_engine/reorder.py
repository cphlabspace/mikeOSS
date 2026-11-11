"""Stage 2: reorder point / reorder quantity engines.

Three methods, routed by demand pattern:
  standard  (smooth, erratic)   — normal lead-time demand
  croston   (intermittent)      — Croston-type demand rate
  min_max   (lumpy)             — max-week heuristic, human review

Two model profiles share the same formula shapes

    ROP = ceil(expected lead-time demand + safety stock)
    ROQ = ceil(daily_rate x order_frequency_days)

and differ in the estimators behind them:

  classic      daily_rate = 16-week average; safety stock =
               z x std(weekly)/sqrt(7) x sqrt(L); Croston rate for
               intermittent items with the same normal safety stock.
  statistical  daily_rate from the best-fitting exponential-smoothing
               model (level / SES / damped trend); safety stock from the
               forecast-error variance over the lead time; intermittent
               items use the Syntetos-Boylan corrected Croston rate and a
               negative-binomial quantile as the reorder point.

Both add lead-time uncertainty when lead_time_cv > 0:
    var(lead-time demand) += (daily_rate x lead_time_cv x L)^2

Design rule (do not "optimize"): ROQ is the standing per-cycle
replenishment quantity. It never depends on the current stock position;
immediate needs are covered by the PO quantity computed in urgency.py.
"""

from __future__ import annotations

import math
import statistics
from typing import Sequence

from .forecast import discrete_quantile, sba_factor, select_forecast
from .models import (Confidence, EngineConfig, Gate, Method, Pattern,
                     SkuRecord, Trend)


# ---------------------------------------------------------------------------
# Stock qualification gate
# ---------------------------------------------------------------------------

def qualify(record: SkuRecord) -> tuple[Gate, str]:
    """Decide stock / review / no_stock before any ROP math.

    Hard blockers (blocked, hidden from web) win over everything,
    then the human-review conditions, then the stock criteria.
    """
    if record.blocked:
        return Gate.NO_STOCK, "Item is blocked in the ERP."
    if not record.show_on_web:
        return Gate.NO_STOCK, "Item is not shown on the web."

    if record.pattern == Pattern.LUMPY and record.abc in ("A", "B"):
        return Gate.REVIEW, (
            "Lumpy demand on an important (A/B) item — reorder point needs "
            "a human decision.")
    if record.trend == Trend.NEW_ITEM:
        return Gate.REVIEW, (
            "New item with no history in the first 8 weeks — use the "
            "sales-order backlog as the demand signal.")
    if record.trend == Trend.END_OF_LIFE:
        return Gate.REVIEW, (
            "Demand stopped in the last 8 weeks — looks end-of-life; "
            "confirm before reordering.")

    if record.active_weeks >= 3:
        return Gate.STOCK, ""

    if record.active_weeks == 0:
        return Gate.NO_STOCK, "No sales in the last 16 weeks."
    return Gate.NO_STOCK, (
        f"Only {record.active_weeks} week(s) with sales in the last 16 — "
        f"too little history to stock.")


# ---------------------------------------------------------------------------
# Demand-rate estimators
# ---------------------------------------------------------------------------

def standard_rates(series: Sequence[int]) -> tuple[float, float]:
    """(daily_rate, daily_std) from the weekly series."""
    daily_rate = statistics.fmean(series) / 7 if series else 0.0
    weekly_std = statistics.stdev(series) if len(series) > 1 else 0.0
    return daily_rate, weekly_std / math.sqrt(7)


def croston_rate(series: Sequence[int], alpha: float) -> float:
    """Croston's method: smooth non-zero demand sizes and inter-demand
    intervals separately; rate = size estimate / interval estimate.

    z_hat starts at the first non-zero demand, p_hat at the number of
    weeks it took for that demand to appear.
    """
    demands: list[int] = []
    intervals: list[int] = []
    weeks_since = 0
    for value in series:
        weeks_since += 1
        if value > 0:
            demands.append(value)
            intervals.append(weeks_since)
            weeks_since = 0
    if not demands:
        return 0.0

    z_hat = float(demands[0])
    p_hat = float(intervals[0])
    for z, p in zip(demands[1:], intervals[1:]):
        z_hat = alpha * z + (1 - alpha) * z_hat
        p_hat = alpha * p + (1 - alpha) * p_hat
    return (z_hat / p_hat) / 7


# ---------------------------------------------------------------------------
# ROP / ROQ
# ---------------------------------------------------------------------------

def compute_reorder(record: SkuRecord, config: EngineConfig) -> None:
    """Set gate, method, rates and (for stock items) ROP/ROQ."""
    series = record.weekly_sales_capped
    record.gate, record.gate_reason = qualify(record)

    # Baseline rate for days-of-stock maths on every item, whatever the gate.
    record.daily_rate, record.daily_std = standard_rates(series)

    if record.gate == Gate.NO_STOCK:
        record.method = Method.NONE
        if record.pattern == Pattern.LUMPY and record.abc == "C":
            record.review_note = ("Lumpy C item — keep ROP at 0 and handle "
                                  "as make-to-order.")
        return

    if record.pattern == Pattern.LUMPY:
        # Method 3 (min-max). A/B items: ROP = largest single week (raw,
        # uncapped — a real spike is exactly what min-max must cover) and
        # flag for human review. C items: ROP 0, make-to-order.
        record.method = Method.MIN_MAX
        if record.abc in ("A", "B"):
            record.rop = max(record.weekly_sales_raw)
            record.roq = record.rop
            record.review_note = ("Min-max: ROP set to the largest single "
                                  "week of demand. Review before use.")
        else:
            record.rop = 0
            record.roq = 0
            record.review_note = ("Lumpy C item — ROP kept at 0; handle as "
                                  "make-to-order.")
        return

    if record.gate == Gate.REVIEW:
        # New-item / end-of-life: no trustworthy ROP from history.
        record.method = Method.NONE
        return

    record.method = (Method.CROSTON
                     if record.pattern == Pattern.INTERMITTENT
                     else Method.STANDARD)
    if record.method == Method.CROSTON and record.active_weeks < 6:
        record.confidence = Confidence.LOW

    level = config.service_levels[record.segment]
    record.service_level = level.service_level
    if config.model_profile == "classic":
        _classic(record, config, series, level.z_score)
    else:
        _statistical(record, config, series, level.z_score,
                     level.service_level)
    record.roq = math.ceil(record.daily_rate * config.order_frequency_days)


def _lead_time_variance(daily_rate: float, lead: int,
                        config: EngineConfig) -> float:
    """Extra lead-time-demand variance from an uncertain lead time."""
    return (daily_rate * config.lead_time_cv * lead) ** 2


def _classic(record: SkuRecord, config: EngineConfig, series: Sequence[int],
             z: float) -> None:
    """The original formulas: 16-week average and sqrt(L) safety stock."""
    lead = record.lead_time_days
    if record.method == Method.CROSTON:
        record.daily_rate = croston_rate(series, config.croston_alpha)
        record.forecast_model = "croston"
    else:
        record.forecast_model = "mean"
    record.distribution = "normal"
    record.ltd_mean = record.daily_rate * lead
    record.ltd_std = math.sqrt(
        record.daily_std ** 2 * lead
        + _lead_time_variance(record.daily_rate, lead, config))
    record.safety_stock = z * record.ltd_std
    record.rop = math.ceil(record.ltd_mean + record.safety_stock)


def _statistical(record: SkuRecord, config: EngineConfig,
                 series: Sequence[int], z: float, service_level: float) -> None:
    lead = record.lead_time_days
    weeks = lead / 7

    if record.method == Method.CROSTON:
        # Syntetos-Boylan Approximation: Croston's rate is biased upwards
        # by a factor 1/(1 - alpha/2); correct it.
        record.daily_rate = (croston_rate(series, config.croston_alpha)
                             * sba_factor(config.croston_alpha))
        record.forecast_model = "sba"
        record.forecast_alpha = config.croston_alpha
        weekly_variance = statistics.variance(series) if len(series) > 1 else 0.0
        record.ltd_mean = record.daily_rate * lead
        variance = (weekly_variance * weeks
                    + _lead_time_variance(record.daily_rate, lead, config))
        record.ltd_std = math.sqrt(variance)
        # Intermittent lead-time demand is skewed and discrete: take the
        # service-level quantile of a negative binomial, not mean + z*sigma.
        record.rop, record.distribution = discrete_quantile(
            record.ltd_mean, variance, service_level)
        record.safety_stock = max(0.0, record.rop - record.ltd_mean)
        return

    forecast = select_forecast(series)
    record.forecast_model = forecast.model
    record.forecast_alpha = forecast.alpha if forecast.model != "mean" else None
    record.distribution = "normal"
    record.ltd_mean = forecast.cumulative(weeks)
    record.daily_rate = record.ltd_mean / lead if lead else 0.0
    record.daily_std = forecast.sigma / math.sqrt(7)
    record.ltd_std = math.sqrt(
        forecast.cumulative_variance(weeks)
        + _lead_time_variance(record.daily_rate, lead, config))
    record.safety_stock = z * record.ltd_std
    record.rop = math.ceil(record.ltd_mean + record.safety_stock)


def run_reorder(records: list[SkuRecord], config: EngineConfig) -> None:
    for rec in records:
        compute_reorder(rec, config)
