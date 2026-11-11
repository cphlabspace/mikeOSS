"""Statistical demand models used by the "statistical" model profile.

Everything here is textbook inventory statistics, implemented with the
standard library only so each number can be re-derived by hand:

* Mann-Kendall trend test       — is the trend real or noise?
* Exponential smoothing family  — constant level, simple exponential
  smoothing (SES) and damped-trend Holt, in error-correction form.
  The constant-level model is the alpha = 0 member of the family, so the
  "classic" 16-week average is what you get whenever the data does not
  support anything more elaborate.
* Lead-time demand variance     — exact cumulative forecast-error
  variance from the model's psi-weights (not a plain sqrt(L) rule).
* Syntetos-Boylan Approximation — bias-corrected Croston for
  intermittent demand.
* Negative binomial quantile    — reorder point for intermittent demand,
  where the normal approximation is known to be poor.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Sequence

DAMPING_PHI = 0.85
SES_ALPHAS = (0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5)
HOLT_ALPHAS = (0.1, 0.2, 0.3, 0.4, 0.5)
HOLT_BETAS = (0.01, 0.05, 0.1)
MK_CRITICAL_Z = 1.96          # two-sided 5 %
MIN_WEEKS_FOR_SMOOTHING = 8   # below this, only the constant level is used


# ---------------------------------------------------------------------------
# Trend test
# ---------------------------------------------------------------------------

def mann_kendall_z(series: Sequence[float]) -> float:
    """Mann-Kendall Z statistic with tie and continuity corrections.

    |Z| > 1.96 means a monotonic trend at the 5 % level. Non-parametric,
    so one large week cannot fake a trend the way it can with a
    regression slope.
    """
    n = len(series)
    if n < 4:
        return 0.0
    s = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            diff = series[j] - series[i]
            s += (diff > 0) - (diff < 0)
    ties: dict[float, int] = {}
    for v in series:
        ties[v] = ties.get(v, 0) + 1
    var_s = (n * (n - 1) * (2 * n + 5)
             - sum(t * (t - 1) * (2 * t + 5) for t in ties.values())) / 18
    if var_s <= 0:
        return 0.0
    if s > 0:
        return (s - 1) / math.sqrt(var_s)
    if s < 0:
        return (s + 1) / math.sqrt(var_s)
    return 0.0


# ---------------------------------------------------------------------------
# Exponential smoothing family (error-correction form)
#
#   forecast_t = level + phi * trend
#   e_t        = y_t - forecast_t
#   level      = level + phi * trend + alpha * e_t
#   trend      = phi * trend + beta * e_t
#
# alpha = beta = 0            -> constant level (the plain average)
# beta  = 0, trend = 0        -> simple exponential smoothing
# beta  > 0, phi = 0.85       -> damped-trend Holt
# ---------------------------------------------------------------------------

@dataclass
class Forecast:
    model: str        # "mean" | "ses" | "damped_trend"
    level: float      # weekly level after the last observation
    trend: float      # weekly trend after the last observation
    alpha: float
    beta: float
    phi: float
    sigma: float      # std dev of one-week-ahead forecast errors
    params: int       # fitted parameters, for the fit penalty

    def weekly_forecast(self, h: int) -> float:
        """Forecast for week h ahead (h >= 1), never negative."""
        damp = sum(self.phi ** i for i in range(1, h + 1))
        return max(0.0, self.level + self.trend * damp)

    def cumulative(self, weeks: float) -> float:
        """Expected demand over the next `weeks` (may be fractional)."""
        whole = int(math.floor(weeks))
        total = sum(self.weekly_forecast(h) for h in range(1, whole + 1))
        return total + (weeks - whole) * self.weekly_forecast(whole + 1)

    def _cumulative_variance_whole(self, weeks: int) -> float:
        # Cumulative error over H weeks = sum over shocks of
        # (psi_0 + ... + psi_m), with psi_0 = 1 and
        # psi_j = alpha + beta * (phi + ... + phi^j).
        total, running, damp = 0.0, 0.0, 0.0
        for m in range(weeks):
            if m == 0:
                psi = 1.0
            else:
                damp += self.phi ** m
                psi = self.alpha + self.beta * damp
            running += psi
            total += running * running
        return self.sigma ** 2 * total

    def cumulative_variance(self, weeks: float) -> float:
        """Variance of the forecast error of cumulative(weeks)."""
        lo = int(math.floor(weeks))
        v_lo = self._cumulative_variance_whole(lo)
        v_hi = self._cumulative_variance_whole(lo + 1)
        return v_lo + (weeks - lo) * (v_hi - v_lo)


def _run(series: Sequence[float], level: float, trend: float, alpha: float,
         beta: float, phi: float) -> tuple[float, float, float]:
    """Return (sum of squared one-step errors, final level, final trend)."""
    sse = 0.0
    for y in series:
        forecast = level + phi * trend
        error = y - forecast
        sse += error * error
        level = forecast + alpha * error
        trend = phi * trend + beta * error
    return sse, level, trend


def _sigma(sse: float, n: int, params: int) -> float:
    return math.sqrt(sse / max(1, n - params))


def _ols_line(series: Sequence[float]) -> tuple[float, float]:
    """(intercept at t = 0, slope) of the least-squares line, t = 1..n."""
    n = len(series)
    t_mean = (n + 1) / 2
    y_mean = statistics.fmean(series)
    sxx = sum((t - t_mean) ** 2 for t in range(1, n + 1))
    sxy = sum((t - t_mean) * (y - y_mean)
              for t, y in zip(range(1, n + 1), series))
    slope = sxy / sxx if sxx else 0.0
    return y_mean - slope * t_mean, slope


def select_forecast(series: Sequence[float]) -> Forecast:
    """Pick the best of constant level / SES / damped-trend Holt.

    Models are compared on one-week-ahead squared error divided by
    (n - number of fitted parameters), so a more flexible model has to
    earn its extra parameters. The trend model is only a candidate when
    the Mann-Kendall test finds a significant trend.
    """
    n = len(series)
    mean = statistics.fmean(series) if n else 0.0

    sse, _, _ = _run(series, mean, 0.0, 0.0, 0.0, 0.0)
    best = Forecast("mean", mean, 0.0, 0.0, 0.0, 0.0, _sigma(sse, n, 1), 1)
    if n < MIN_WEEKS_FOR_SMOOTHING:
        return best

    for alpha in SES_ALPHAS:
        sse, level, _ = _run(series, mean, 0.0, alpha, 0.0, 0.0)
        candidate = Forecast("ses", level, 0.0, alpha, 0.0, 0.0,
                             _sigma(sse, n, 2), 2)
        if candidate.sigma < best.sigma:
            best = candidate

    if abs(mann_kendall_z(series)) > MK_CRITICAL_Z:
        intercept, slope = _ols_line(series)
        # Start the damped recursion so that level + phi * trend equals
        # the fitted line's value for week 1.
        trend0 = slope / DAMPING_PHI
        level0 = intercept
        for alpha in HOLT_ALPHAS:
            for beta in HOLT_BETAS:
                sse, level, trend = _run(series, level0, trend0, alpha, beta,
                                         DAMPING_PHI)
                candidate = Forecast("damped_trend", level, trend, alpha,
                                     beta, DAMPING_PHI, _sigma(sse, n, 4), 4)
                if candidate.sigma < best.sigma:
                    best = candidate
    return best


# ---------------------------------------------------------------------------
# Intermittent demand
# ---------------------------------------------------------------------------

def sba_factor(alpha: float) -> float:
    """Syntetos-Boylan bias correction for Croston's rate: 1 - alpha/2."""
    return 1 - alpha / 2


def discrete_quantile(mean: float, variance: float, p: float) -> tuple[int, str]:
    """Smallest s with P(demand <= s) >= p, and the distribution used.

    Negative binomial fitted by moments when demand is over-dispersed
    (variance > mean), Poisson otherwise. For very large means the
    discrete recursion underflows and adds nothing, so the normal
    quantile is used instead.
    """
    if mean <= 0:
        return 0, "none"
    variance = max(variance, 0.0)
    if mean > 400:
        z = statistics.NormalDist().inv_cdf(p)
        return max(0, math.ceil(mean + z * math.sqrt(variance))), "normal"

    if variance <= mean * 1.0001:
        name = "poisson"
        pmf = math.exp(-mean)

        def step(k: int, current: float) -> float:
            return current * mean / (k + 1)
    else:
        name = "negative_binomial"
        r = mean * mean / (variance - mean)
        q = r / (r + mean)                 # P(success)
        pmf = q ** r

        def step(k: int, current: float) -> float:
            return current * (k + r) / (k + 1) * (1 - q)

    cdf, k = pmf, 0
    limit = int(mean + 60 * math.sqrt(max(variance, mean)) + 100)
    while cdf < p and k < limit:
        pmf = step(k, pmf)
        k += 1
        cdf += pmf
    return k, name
