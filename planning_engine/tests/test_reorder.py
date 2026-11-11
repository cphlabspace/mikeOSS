"""Reorder tests with hand-calculated expected values.

Each method gets one SKU whose ROP/ROQ is worked out by hand in the
comments so the arithmetic is auditable.
"""

import math

import pytest

from planning_engine.classify import classify_records
from planning_engine.models import (Confidence, EngineConfig, Gate, Method,
                                     Pattern, Trend)
from planning_engine.reorder import (compute_reorder, croston_rate, qualify,
                                      standard_rates)

from conftest import make_record


def _prep(rec, abc, xyz, pattern):
    """Set classification fields directly so the math is deterministic."""
    rec.weekly_sales_capped = list(rec.weekly_sales_raw)
    rec.active_weeks = sum(1 for v in rec.weekly_sales_capped if v > 0)
    rec.total_sales_16w = sum(rec.weekly_sales_capped)
    rec.abc, rec.xyz, rec.pattern = abc, xyz, pattern


# ---------------------------------------------------------------------------
# Method 1 — Standard (smooth)
# ---------------------------------------------------------------------------

def test_standard_rop_roq_hand_calc():
    # Classic profile; target 40, order_freq 14, lead default 14.
    cfg = EngineConfig(model_profile="classic")
    # Series alternates 40/60, 16 weeks. Segment AX -> z = 2.33, lead 14.
    #   mean weekly       = 50              -> daily_rate = 50/7 = 7.142857
    #   sample std (n-1)  = sqrt(1600/15)   = 10.327956
    #   daily_std         = 10.327956/sqrt(7) = 3.903562
    #   safety_stock      = 2.33 * 3.903562 * sqrt(14) = 34.0324
    #   ROP = ceil(7.142857*14 + 34.0324)  = ceil(134.0324) = 135
    #   ROQ = ceil(7.142857*14)            = ceil(100.0)     = 100
    rec = make_record([40, 60] * 8, lead_time_days=14)
    _prep(rec, "A", "X", Pattern.SMOOTH)
    compute_reorder(rec, cfg)

    assert rec.gate == Gate.STOCK
    assert rec.method == Method.STANDARD
    assert rec.daily_rate == pytest.approx(50 / 7)
    assert rec.rop == 135
    assert rec.roq == 100


def test_standard_rates_helper():
    daily_rate, daily_std = standard_rates([40, 60] * 8)
    assert daily_rate == pytest.approx(50 / 7)
    assert daily_std == pytest.approx(math.sqrt(1600 / 15) / math.sqrt(7))


# ---------------------------------------------------------------------------
# Method 2 — Croston (intermittent)
# ---------------------------------------------------------------------------

def test_croston_rate_hand_calc():
    # Series: 5 demands at weeks 3,6,9,12,14.
    #   demands   = [12, 14, 11, 13, 12]
    #   intervals = [ 3,  3,  3,  3,  2]
    #   alpha     = 0.15, z0 = 12, p0 = 3
    #   z: 12 -> 12.3 -> 12.105 -> 12.23925 -> 12.2033625
    #   p:  3 ->  3.0 ->  3.0   ->  3.0     ->  2.85
    #   rate = (12.2033625 / 2.85) / 7 = 0.611697
    weeks = [0, 0, 12, 0, 0, 14, 0, 0, 11, 0, 0, 13, 0, 12, 0, 0]
    rate = croston_rate(weeks, alpha=0.15)
    assert rate == pytest.approx((12.2033625 / 2.85) / 7, rel=1e-6)


def test_croston_rop_roq_hand_calc():
    cfg = EngineConfig(model_profile="classic")
    # Classic profile. Same series, segment CZ -> z = 1.28, lead 14.
    #   daily_rate (Croston)      = 0.611697
    #   daily_std (standard) of the series:
    #     mean = 62/16 = 3.875, sample std = sqrt(533.75/15) = 5.965178
    #     daily_std = 5.965178/sqrt(7) = 2.254784
    #   safety = 1.28 * 2.254784 * sqrt(14) = 10.7997
    #   ROP = ceil(0.611697*14 + 10.7997) = ceil(19.3635) = 20
    #   ROQ = ceil(0.611697*14)           = ceil(8.5638)  = 9
    weeks = [0, 0, 12, 0, 0, 14, 0, 0, 11, 0, 0, 13, 0, 12, 0, 0]
    rec = make_record(weeks, lead_time_days=14)
    _prep(rec, "C", "Z", Pattern.INTERMITTENT)
    compute_reorder(rec, cfg)

    assert rec.method == Method.CROSTON
    assert rec.confidence == Confidence.LOW  # 5 active weeks < 6
    assert rec.rop == 20
    assert rec.roq == 9


# ---------------------------------------------------------------------------
# Method 3 — Min-max (lumpy)
# ---------------------------------------------------------------------------

def test_lumpy_ab_uses_raw_max_week():
    cfg = EngineConfig()
    # Lumpy A item: ROP = largest single (raw) week = 480, flagged.
    weeks = [0, 0, 480, 0, 0, 0, 6, 0, 0, 0, 5, 0, 0, 0, 0, 8]
    rec = make_record(weeks, lead_time_days=14)
    _prep(rec, "A", "Z", Pattern.LUMPY)
    compute_reorder(rec, cfg)

    assert rec.method == Method.MIN_MAX
    assert rec.rop == 480
    assert rec.review_note


def test_lumpy_c_is_make_to_order():
    cfg = EngineConfig()
    weeks = [0, 0, 480, 0, 0, 0, 6, 0, 0, 0, 5, 0, 0, 0, 0, 8]
    rec = make_record(weeks, lead_time_days=14)
    _prep(rec, "C", "Z", Pattern.LUMPY)
    compute_reorder(rec, cfg)

    assert rec.method == Method.MIN_MAX
    assert rec.rop == 0
    assert "make-to-order" in rec.review_note


# ---------------------------------------------------------------------------
# CRITICAL design rule: ROQ never depends on stock position.
# ---------------------------------------------------------------------------

def test_roq_independent_of_stock_position():
    cfg = EngineConfig()
    weeks = [40, 60] * 8
    empty = make_record(weeks, physical_inventory=0)
    full = make_record(weeks, physical_inventory=99999)
    for r in (empty, full):
        _prep(r, "A", "X", Pattern.SMOOTH)
        compute_reorder(r, cfg)
    assert empty.roq == full.roq  # identical regardless of stock on hand


def test_roq_scales_with_order_frequency():
    base = EngineConfig()
    longer = EngineConfig(order_frequency_days=28)
    out = []
    for cfg in (base, longer):
        rec = make_record([40, 60] * 8)
        _prep(rec, "A", "X", Pattern.SMOOTH)
        compute_reorder(rec, cfg)
        out.append(rec.roq)
    assert out[1] == pytest.approx(out[0] * 2, abs=1)  # 28d ~ 2x the 14d ROQ


# ---------------------------------------------------------------------------
# Service-level table is config-driven.
# ---------------------------------------------------------------------------

def test_segment_z_lookup():
    cfg = EngineConfig()
    assert cfg.z_for_segment("A", "X") == 2.33
    assert cfg.z_for_segment("C", "Z") == 1.28
    assert cfg.z_for_segment("B", "Y") == 1.75


# ---------------------------------------------------------------------------
# Qualification gate.
# ---------------------------------------------------------------------------

def test_gate_blocked_is_no_stock():
    rec = make_record([50] * 16, blocked=True)
    rec.active_weeks = 16
    gate, reason = qualify(rec)
    assert gate == Gate.NO_STOCK and "blocked" in reason.lower()


def test_gate_not_on_web_is_no_stock():
    rec = make_record([50] * 16, show_on_web=False)
    rec.active_weeks = 16
    gate, _ = qualify(rec)
    assert gate == Gate.NO_STOCK


def test_gate_lumpy_ab_is_review():
    rec = make_record([0, 0, 480, 0, 0, 0, 6, 0, 0, 0, 5, 0, 0, 0, 0, 8])
    rec.active_weeks = 4
    rec.pattern = Pattern.LUMPY
    rec.abc = "A"
    gate, _ = qualify(rec)
    assert gate == Gate.REVIEW


def test_gate_new_item_is_review():
    rec = make_record([0] * 8 + [5, 10, 15, 20, 25, 30, 35, 40])
    rec.active_weeks = 8
    rec.trend = Trend.NEW_ITEM
    gate, _ = qualify(rec)
    assert gate == Gate.REVIEW


def test_gate_too_few_active_weeks_is_no_stock():
    rec = make_record([0] * 14 + [5, 5])
    rec.active_weeks = 2
    gate, _ = qualify(rec)
    assert gate == Gate.NO_STOCK


def test_gate_qualifies_stock():
    rec = make_record([50] * 16)
    rec.active_weeks = 16
    rec.pattern = Pattern.SMOOTH
    gate, _ = qualify(rec)
    assert gate == Gate.STOCK
