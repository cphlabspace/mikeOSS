"""Classification tests: outlier cap, ABC Pareto, XYZ bands, pattern, trend."""

import pytest

from planning_engine.classify import (assign_abc, cap_outliers,
                                       classify_pattern, classify_records,
                                       classify_trend,
                                       coefficient_of_variation)
from planning_engine.models import EngineConfig, Pattern, Trend

from conftest import make_record


# ---------------------------------------------------------------------------
# Outlier capping
# ---------------------------------------------------------------------------

def test_outlier_cap_caps_spike():
    cfg = EngineConfig()  # multiple 3.0
    # 16 non-zero weeks, median = 20.5, cap = ceil(3*20.5) = 62; the 200
    # spike (week 5) is capped down to 62.
    weeks = [20, 22, 19, 21, 200, 20, 22, 21, 19, 20, 22, 18, 21, 20, 19, 21]
    rec = make_record(weeks)
    cap_outliers(rec, cfg)
    assert rec.outlier_capped is True
    assert max(rec.weekly_sales_capped) == 62
    assert "W5" in rec.capped_weeks


def test_outlier_cap_leaves_normal_series():
    cfg = EngineConfig()
    weeks = [20, 22, 19, 21, 23, 20, 22, 21, 19, 20, 22, 18, 21, 20, 19, 21]
    rec = make_record(weeks)
    cap_outliers(rec, cfg)
    assert rec.outlier_capped is False
    assert rec.weekly_sales_capped == weeks


def test_outlier_cap_skips_too_few_points():
    cfg = EngineConfig()
    rec = make_record([0] * 15 + [99])
    cap_outliers(rec, cfg)
    assert rec.weekly_sales_capped == [0] * 15 + [99]


# ---------------------------------------------------------------------------
# CV / XYZ
# ---------------------------------------------------------------------------

def test_cv_zero_for_flat_series():
    assert coefficient_of_variation([5] * 16) == pytest.approx(0.0)


def test_cv_none_when_mean_zero():
    assert coefficient_of_variation([0] * 16) is None


def test_xyz_bands():
    cfg = EngineConfig()
    smooth = make_record([100, 102, 98, 101, 99, 100, 103, 97, 100, 101,
                          99, 102, 98, 100, 101, 99])
    classify_records([smooth], cfg)
    assert smooth.xyz == "X"

    z = make_record([0, 0, 90, 0, 0, 5, 0, 0, 80, 0, 0, 2, 0, 70, 0, 0])
    classify_records([z], cfg)
    assert z.xyz == "Z"


def test_xyz_z_when_fewer_than_three_active_weeks():
    cfg = EngineConfig()
    rec = make_record([0] * 14 + [5, 5])
    classify_records([rec], cfg)
    assert rec.xyz == "Z"


# ---------------------------------------------------------------------------
# ABC Pareto
# ---------------------------------------------------------------------------

def test_abc_split():
    cfg = EngineConfig()
    # One dominant item, a mid item, a tail item, and a zero-sales item.
    big = make_record([100] * 16, item_no="BIG", cost_price=100.0)    # rev 160000
    mid = make_record([20] * 16, item_no="MID", cost_price=10.0)      # rev 3200
    small = make_record([5] * 16, item_no="SMALL", cost_price=2.0)    # rev 160
    zero = make_record([0] * 16, item_no="ZERO", cost_price=50.0)     # rev 0
    recs = [big, mid, small, zero]
    for r in recs:
        cap_outliers(r, cfg)
        r.total_sales_16w = sum(r.weekly_sales_capped)
        r.revenue_16w = r.total_sales_16w * r.cost_price
    assign_abc(recs, cfg)
    assert big.abc == "A"        # top item always A
    assert zero.abc == "C"       # zero revenue always C
    assert small.abc == "C"


def test_zero_cost_forces_c():
    cfg = EngineConfig()
    rec = make_record([80] * 16, cost_price=0.0)
    classify_records([rec], cfg)
    assert rec.zero_cost is True
    assert rec.revenue_16w == 0.0
    assert rec.abc == "C"


# ---------------------------------------------------------------------------
# Pattern
# ---------------------------------------------------------------------------

def test_pattern_smooth():
    cfg = EngineConfig()
    rec = make_record([50, 52, 48, 51, 49, 50, 53, 47, 50, 51, 49, 52,
                       48, 50, 51, 49])
    classify_records([rec], cfg)
    assert rec.pattern == Pattern.SMOOTH


def test_pattern_erratic():
    cfg = EngineConfig()
    rec = make_record([5, 60, 8, 55, 4, 70, 6, 50, 9, 65, 5, 58, 7, 62, 6, 54])
    classify_records([rec], cfg)
    assert rec.pattern == Pattern.ERRATIC


def test_pattern_intermittent():
    cfg = EngineConfig()
    rec = make_record([0, 0, 12, 0, 0, 14, 0, 0, 11, 0, 0, 13, 0, 12, 0, 0])
    classify_records([rec], cfg)
    assert rec.pattern == Pattern.INTERMITTENT


def test_pattern_lumpy_few_active_weeks():
    cfg = EngineConfig()
    rec = make_record([0, 0, 0, 9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
    classify_records([rec], cfg)
    assert rec.pattern == Pattern.LUMPY


def test_pattern_lumpy_spike_dominates():
    cfg = EngineConfig()
    # 4 active weeks (so NOT caught by the <4 rule); after capping the
    # series is [0]*12 + [1, 1, 1, 3], whose CV > 1 and max > 5x mean —
    # the "spike dominates" clause routes it to lumpy.
    rec = make_record([0] * 12 + [1, 1, 1, 50])
    classify_records([rec], cfg)
    assert rec.pattern == Pattern.LUMPY


# ---------------------------------------------------------------------------
# Trend
# ---------------------------------------------------------------------------

def test_trend_rising():
    rec = make_record([10, 10, 10, 10, 10, 10, 10, 10,
                       20, 20, 20, 20, 20, 20, 20, 20])
    rec.weekly_sales_capped = rec.weekly_sales_raw
    assert classify_trend(rec) == Trend.RISING


def test_trend_declining():
    rec = make_record([20, 20, 20, 20, 20, 20, 20, 20,
                       10, 10, 10, 10, 10, 10, 10, 10])
    rec.weekly_sales_capped = rec.weekly_sales_raw
    assert classify_trend(rec) == Trend.DECLINING


def test_trend_new_item():
    rec = make_record([0, 0, 0, 0, 0, 0, 0, 0, 5, 10, 15, 20, 25, 30, 35, 40])
    rec.weekly_sales_capped = rec.weekly_sales_raw
    assert classify_trend(rec) == Trend.NEW_ITEM


def test_trend_end_of_life():
    rec = make_record([40, 35, 30, 25, 20, 15, 10, 5, 0, 0, 0, 0, 0, 0, 0, 0])
    rec.weekly_sales_capped = rec.weekly_sales_raw
    assert classify_trend(rec) == Trend.END_OF_LIFE


def test_trend_stable_when_all_zero():
    rec = make_record([0] * 16)
    rec.weekly_sales_capped = rec.weekly_sales_raw
    assert classify_trend(rec) == Trend.STABLE


def test_npi_flag_follows_new_item():
    cfg = EngineConfig()
    rec = make_record([0, 0, 0, 0, 0, 0, 0, 0, 5, 10, 15, 20, 25, 30, 35, 40])
    classify_records([rec], cfg)
    assert rec.is_npi is True
