"""Statistical model tests, with the arithmetic worked out in comments."""

import math

import pytest

from planning_engine.forecast import (Forecast, _run, discrete_quantile,
                                       mann_kendall_z, sba_factor,
                                       select_forecast)
from planning_engine.models import EngineConfig, Method, Pattern
from planning_engine.reorder import compute_reorder

from conftest import make_record


def _prep(rec, abc, xyz, pattern):
    rec.weekly_sales_capped = list(rec.weekly_sales_raw)
    rec.active_weeks = sum(1 for v in rec.weekly_sales_capped if v > 0)
    rec.total_sales_16w = sum(rec.weekly_sales_capped)
    rec.abc, rec.xyz, rec.pattern = abc, xyz, pattern


# ---------------------------------------------------------------------------
# Mann-Kendall trend test
# ---------------------------------------------------------------------------

def test_mann_kendall_increasing():
    # n = 5 strictly increasing: all 10 pairs concordant, S = 10.
    #   Var(S) = n(n-1)(2n+5)/18 = 5*4*15/18 = 16.6667
    #   Z = (S - 1)/sqrt(Var) = 9/4.08248 = 2.2045
    assert mann_kendall_z([1, 2, 3, 4, 5]) == pytest.approx(2.2045, abs=1e-4)


def test_mann_kendall_decreasing_is_negative():
    assert mann_kendall_z([5, 4, 3, 2, 1]) == pytest.approx(-2.2045, abs=1e-4)


def test_mann_kendall_flat_and_short():
    assert mann_kendall_z([7] * 16) == 0.0        # all ties: no variance
    assert mann_kendall_z([1, 2, 3]) == 0.0       # too short to test


def test_mann_kendall_alternating_is_not_a_trend():
    assert abs(mann_kendall_z([40, 60] * 8)) < 1.96


# ---------------------------------------------------------------------------
# Exponential smoothing recursion
# ---------------------------------------------------------------------------

def test_ses_recursion_hand_calc():
    # level0 = 10, alpha = 0.5, series [10, 20]:
    #   week 1: forecast 10, error 0,  level stays 10
    #   week 2: forecast 10, error 10, level = 10 + 0.5*10 = 15
    #   SSE = 0 + 100 = 100
    sse, level, trend = _run([10, 20], 10.0, 0.0, 0.5, 0.0, 0.0)
    assert (sse, level, trend) == (100.0, 15.0, 0.0)


def test_damped_trend_forecasts_hand_calc():
    # level 100, trend 10, phi 0.85:
    #   week 1 = 100 + 10*0.85            = 108.5
    #   week 2 = 100 + 10*(0.85 + 0.7225) = 115.725
    #   2 weeks cumulative   = 224.225
    #   1.5 weeks cumulative = 108.5 + 0.5*115.725 = 166.3625
    f = Forecast("damped_trend", 100.0, 10.0, 0.2, 0.05, 0.85, 1.0, 4)
    assert f.weekly_forecast(1) == pytest.approx(108.5)
    assert f.weekly_forecast(2) == pytest.approx(115.725)
    assert f.cumulative(2) == pytest.approx(224.225)
    assert f.cumulative(1.5) == pytest.approx(166.3625)


def test_forecast_never_negative():
    f = Forecast("damped_trend", 5.0, -10.0, 0.2, 0.05, 0.85, 1.0, 4)
    assert f.weekly_forecast(3) == 0.0


def test_cumulative_variance_constant_level():
    # alpha = 0: errors are independent, variance grows linearly.
    f = Forecast("mean", 50.0, 0.0, 0.0, 0.0, 0.0, 3.0, 1)
    assert f.cumulative_variance(2) == pytest.approx(18.0)      # 2 * 9
    assert f.cumulative_variance(0.5) == pytest.approx(4.5)     # 0.5 * 9


def test_cumulative_variance_ses_matches_textbook_formula():
    # SES, alpha = 0.2, sigma = 1, H = 3:
    #   sum over m = 0..2 of (1 + m*alpha)^2 = 1 + 1.44 + 1.96 = 4.4
    #   textbook: H*[1 + a(H-1) + a^2(H-1)(2H-1)/6]
    #           = 3*[1 + 0.4 + 0.04*2*5/6] = 4.4
    f = Forecast("ses", 50.0, 0.0, 0.2, 0.0, 0.0, 1.0, 2)
    assert f.cumulative_variance(3) == pytest.approx(4.4)
    # 2.5 weeks interpolates between H=2 (2.44) and H=3 (4.4): 3.42
    assert f.cumulative_variance(2.5) == pytest.approx(3.42)


# ---------------------------------------------------------------------------
# Model selection
# ---------------------------------------------------------------------------

def test_stationary_series_keeps_the_plain_average():
    f = select_forecast([40, 60] * 8)
    assert f.model == "mean"
    assert f.level == pytest.approx(50.0)
    assert f.sigma == pytest.approx(math.sqrt(1600 / 15))  # sample std


def test_rising_series_selects_damped_trend():
    series = [30, 32, 31, 35, 38, 40, 44, 47, 50, 54, 57, 60, 64, 68, 72, 75]
    f = select_forecast(series)
    assert f.model == "damped_trend"
    # Next week should be near the latest sales, not the 16-week average
    # of 50.4.
    assert 72 < f.weekly_forecast(1) < 85


def test_level_shift_selects_ses():
    # Demand stepped from ~20 to ~40 and stayed there: no ongoing trend,
    # but the recent level is what matters.
    series = [20, 21, 19, 20, 22, 20, 19, 21, 40, 41, 39, 40, 42, 40, 39, 41]
    f = select_forecast(series)
    assert f.model in ("ses", "damped_trend")
    assert f.level > 35


def test_short_history_uses_the_average():
    assert select_forecast([5, 9, 7, 6]).model == "mean"


# ---------------------------------------------------------------------------
# Intermittent demand
# ---------------------------------------------------------------------------

def test_sba_factor():
    assert sba_factor(0.15) == pytest.approx(0.925)


def test_poisson_quantile_hand_calc():
    # Poisson(2) cdf: 0.1353, 0.4060, 0.6767, 0.8571, 0.9473, 0.9834
    assert discrete_quantile(2.0, 2.0, 0.90) == (4, "poisson")
    assert discrete_quantile(2.0, 2.0, 0.95) == (5, "poisson")


def test_negative_binomial_quantile_hand_calc():
    # mean 2, variance 6 -> r = 4/(6-2) = 1, q = 1/3: a geometric
    # distribution with cdf(k) = 1 - (2/3)^(k+1).
    #   cdf(4) = 0.8683 < 0.90 <= cdf(5) = 0.9122  -> 5
    assert discrete_quantile(2.0, 6.0, 0.90) == (5, "negative_binomial")


def test_quantile_edge_cases():
    assert discrete_quantile(0.0, 0.0, 0.95) == (0, "none")
    k, name = discrete_quantile(1000.0, 2500.0, 0.975)
    # Large mean: normal quantile, 1000 + 1.96*50 = 1098.
    assert name == "normal" and k == 1098


def test_negative_binomial_exceeds_normal_at_high_service_level():
    # Skewed demand: the normal approximation under-protects in the tail.
    mean, variance = 3.0, 30.0
    k, _ = discrete_quantile(mean, variance, 0.99)
    assert k > mean + 2.33 * math.sqrt(variance)


# ---------------------------------------------------------------------------
# End to end through compute_reorder
# ---------------------------------------------------------------------------

def test_statistical_intermittent_rop_roq_hand_calc():
    cfg = EngineConfig()  # statistical profile is the default
    # Segment CZ -> service level 90 %, lead 14 days = 2 weeks.
    #   Croston rate          = 0.611697 /day   (see test_reorder.py)
    #   SBA correction        x 0.925 = 0.565820 /day
    #   lead-time mean        = 0.565820 * 14 = 7.9215
    #   weekly variance       = 533.75/15 = 35.5833 -> x 2 weeks = 71.1667
    #   negative binomial     r = 7.9215^2/(71.1667 - 7.9215) = 0.99217
    #                         q = r/(r + mean) = 0.11131
    #   r is ~1, so cdf(k) ~ 1 - (1-q)^(k+1); 0.90 needs k+1 >= 19.5 -> 19
    #   ROQ = ceil(0.565820 * 14) = ceil(7.92) = 8
    weeks = [0, 0, 12, 0, 0, 14, 0, 0, 11, 0, 0, 13, 0, 12, 0, 0]
    rec = make_record(weeks, lead_time_days=14)
    _prep(rec, "C", "Z", Pattern.INTERMITTENT)
    compute_reorder(rec, cfg)

    assert rec.method == Method.CROSTON
    assert rec.forecast_model == "sba"
    assert rec.distribution == "negative_binomial"
    assert rec.daily_rate == pytest.approx(0.565820, abs=1e-5)
    assert rec.rop == 19
    assert rec.roq == 8


def test_statistical_equals_classic_for_stationary_demand():
    # No trend, no level shift: the statistical profile must reproduce the
    # classic hand calculation exactly (ROP 135, ROQ 100).
    out = []
    for profile in ("classic", "statistical"):
        rec = make_record([40, 60] * 8, lead_time_days=14)
        _prep(rec, "A", "X", Pattern.SMOOTH)
        compute_reorder(rec, EngineConfig(model_profile=profile))
        out.append((rec.rop, rec.roq))
    assert out[0] == out[1] == (135, 100)


def test_trend_moves_rop_in_the_right_direction():
    rising = [30, 32, 31, 35, 38, 40, 44, 47, 50, 54, 57, 60, 64, 68, 72, 75]
    for series, compare in ((rising, lambda s, c: s > c),
                            (rising[::-1], lambda s, c: s < c)):
        rops = {}
        for profile in ("classic", "statistical"):
            rec = make_record(series, lead_time_days=14)
            _prep(rec, "A", "X", Pattern.SMOOTH)
            compute_reorder(rec, EngineConfig(model_profile=profile))
            rops[profile] = rec.rop
        assert compare(rops["statistical"], rops["classic"])


def test_lead_time_uncertainty_adds_safety_stock_hand_calc():
    # Classic profile, [40, 60] x 8, AX (z = 2.33), lead 14, cv 0.2:
    #   demand variance over lead time = 3.903562^2 * 14     = 213.333
    #   lead-time variance             = (7.142857*0.2*14)^2 = 400.000
    #   sigma = sqrt(613.333) = 24.7656 -> safety = 2.33 * 24.7656 = 57.70
    #   ROP = ceil(100 + 57.70) = 158      (135 with exact lead times)
    rec = make_record([40, 60] * 8, lead_time_days=14)
    _prep(rec, "A", "X", Pattern.SMOOTH)
    compute_reorder(rec, EngineConfig(model_profile="classic",
                                      lead_time_cv=0.2))
    assert rec.ltd_std == pytest.approx(24.7656, abs=1e-3)
    assert rec.rop == 158


def test_lead_time_cv_is_validated():
    with pytest.raises(ValueError):
        EngineConfig(lead_time_cv=1.5)
