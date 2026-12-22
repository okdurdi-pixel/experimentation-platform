"""Experiment statistics, implemented from scratch.

No scipy: the normal CDF uses math.erf, the inverse CDF uses the
Acklam rational approximation refined by one Halley step (accurate to
~1e-9 over the practical range), and everything else is built on
those two primitives so each formula is auditable in review.

Contents: two-proportion z-test (pooled SE for the test, unpooled for
the CI — the standard pairing), O'Brien-Fleming alpha-spending for
sequential looks (the peeking guard), power / sample-size for
proportions, and CUPED variance reduction.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

_SQRT2 = math.sqrt(2.0)


def normal_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def normal_cdf(x: float) -> float:
    """Phi(x) via the error function: exact to float precision."""
    return 0.5 * (1.0 + math.erf(x / _SQRT2))


# Acklam's coefficients for the inverse normal CDF.
_A = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285984469534e+02,
      1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
_B = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
      6.680131188771972e+01, -1.328068155288572e+01)
_C = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
      -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
_D = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
      3.754408661907416e+00)


def normal_ppf(p: float) -> float:
    """Inverse CDF (quantile). Acklam approximation + one Halley
    refinement step against the erf-based CDF."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    p_low, p_high = 0.02425, 1.0 - 0.02425
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        x = (((((_C[0] * q + _C[1]) * q + _C[2]) * q + _C[3]) * q + _C[4]) * q + _C[5]) / \
            ((((_D[0] * q + _D[1]) * q + _D[2]) * q + _D[3]) * q + 1.0)
    elif p <= p_high:
        q = p - 0.5
        r = q * q
        x = (((((_A[0] * r + _A[1]) * r + _A[2]) * r + _A[3]) * r + _A[4]) * r + _A[5]) * q / \
            (((((_B[0] * r + _B[1]) * r + _B[2]) * r + _B[3]) * r + _B[4]) * r + 1.0)
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        x = -(((((_C[0] * q + _C[1]) * q + _C[2]) * q + _C[3]) * q + _C[4]) * q + _C[5]) / \
            ((((_D[0] * q + _D[1]) * q + _D[2]) * q + _D[3]) * q + 1.0)
    # Halley refinement: drives error to ~1e-12 in the central range.
    err = normal_cdf(x) - p
    u = err * math.sqrt(2.0 * math.pi) * math.exp(0.5 * x * x)
    return x - u / (1.0 + 0.5 * x * u)


@dataclass(frozen=True)
class ZTestResult:
    control_rate: float
    treatment_rate: float
    absolute_lift: float
    relative_lift: float          # vs control; inf if control is 0
    z: float
    p_value: float                # two-sided
    ci_low: float                 # CI on absolute lift (unpooled SE)
    ci_high: float
    alpha: float

    @property
    def significant(self) -> bool:
        return self.p_value < self.alpha

    def summary(self) -> str:
        return (f"control={self.control_rate:.4%} treatment={self.treatment_rate:.4%} "
                f"lift={self.absolute_lift:+.4%} ({self.relative_lift:+.2%} rel) "
                f"z={self.z:.3f} p={self.p_value:.4g} "
                f"CI=[{self.ci_low:+.4%}, {self.ci_high:+.4%}]")


def two_proportion_ztest(control_conv: int, control_n: int,
                         treat_conv: int, treat_n: int,
                         alpha: float = 0.05) -> ZTestResult:
    if control_n <= 0 or treat_n <= 0:
        raise ValueError("sample sizes must be positive")
    if not (0 <= control_conv <= control_n and 0 <= treat_conv <= treat_n):
        raise ValueError("conversions must be within [0, n]")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    p_c, p_t = control_conv / control_n, treat_conv / treat_n
    pooled = (control_conv + treat_conv) / (control_n + treat_n)
    se_pooled = math.sqrt(pooled * (1 - pooled) * (1 / control_n + 1 / treat_n))
    diff = p_t - p_c
    if se_pooled == 0.0:                      # both arms 0% or 100%
        z, p_value = 0.0, 1.0
    else:
        z = diff / se_pooled
        p_value = 2.0 * (1.0 - normal_cdf(abs(z)))
    se_unpooled = math.sqrt(p_c * (1 - p_c) / control_n +
                            p_t * (1 - p_t) / treat_n)
    crit = normal_ppf(1.0 - alpha / 2.0)
    rel = diff / p_c if p_c > 0 else (math.inf if diff > 0 else 0.0)
    return ZTestResult(p_c, p_t, diff, rel, z, p_value,
                       diff - crit * se_unpooled, diff + crit * se_unpooled, alpha)


# --- sequential testing: O'Brien-Fleming alpha spending ---------------
def alpha_spent_obf(info_fraction: float, alpha: float = 0.05) -> float:
    """Lan-DeMets O'Brien-Fleming spending function: how much of the
    total alpha may be spent by the time `info_fraction` of the data
    has arrived. Spends almost nothing early — that is the point."""
    if not 0.0 < info_fraction <= 1.0:
        raise ValueError("info_fraction must be in (0, 1]")
    z = normal_ppf(1.0 - alpha / 4.0)
    return 4.0 * (1.0 - normal_cdf(z / math.sqrt(info_fraction)))


def sequential_boundary(info_fraction: float, alpha: float = 0.05) -> float:
    """Critical |z| at an interim look. Early looks need extreme
    evidence (z ~ 4.9 at 10% of data); the final look is ~1.96.
    Using 1.96 at every peek inflates false positives several-fold;
    this boundary keeps the overall error rate at alpha."""
    spent = alpha_spent_obf(info_fraction, alpha)
    if spent <= 0.0:
        return math.inf
    return normal_ppf(1.0 - spent / 2.0)


# --- power / sample size ------------------------------------------------
def required_sample_size(baseline_rate: float, mde_relative: float,
                         alpha: float = 0.05, power: float = 0.8) -> int:
    """Per-arm n to detect a relative minimum detectable effect on a
    proportion (normal approximation, equal allocation)."""
    if not 0.0 < baseline_rate < 1.0:
        raise ValueError("baseline_rate must be in (0, 1)")
    if mde_relative <= 0:
        raise ValueError("mde_relative must be positive")
    if not (0.0 < alpha < 1.0 and 0.0 < power < 1.0):
        raise ValueError("alpha and power must be in (0, 1)")
    p1 = baseline_rate
    p2 = baseline_rate * (1.0 + mde_relative)
    if p2 >= 1.0:
        raise ValueError("baseline * (1 + mde) must stay below 1")
    p_bar = (p1 + p2) / 2.0
    z_a = normal_ppf(1.0 - alpha / 2.0)
    z_b = normal_ppf(power)
    n = (z_a * math.sqrt(2 * p_bar * (1 - p_bar)) +
         z_b * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 / (p2 - p1) ** 2
    return math.ceil(n)


def achieved_power(baseline_rate: float, mde_relative: float, n_per_arm: int,
                   alpha: float = 0.05) -> float:
    if n_per_arm <= 0:
        raise ValueError("n_per_arm must be positive")
    p1 = baseline_rate
    p2 = baseline_rate * (1.0 + mde_relative)
    if not 0.0 < p1 < 1.0 or p2 >= 1.0 or mde_relative <= 0:
        raise ValueError("invalid rates / mde")
    p_bar = (p1 + p2) / 2.0
    z_a = normal_ppf(1.0 - alpha / 2.0)
    num = abs(p2 - p1) * math.sqrt(n_per_arm) - z_a * math.sqrt(2 * p_bar * (1 - p_bar))
    den = math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
    return normal_cdf(num / den)


# --- CUPED ---------------------------------------------------------------
@dataclass(frozen=True)
class CupedResult:
    theta: float
    adjusted_control_mean: float
    adjusted_treatment_mean: float
    raw_lift: float
    adjusted_lift: float
    variance_reduction: float     # fraction of outcome variance removed
    correlation: float


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _variance(xs: Sequence[float]) -> float:
    m = _mean(xs)
    return sum((x - m) ** 2 for x in xs) / len(xs)


def cuped_adjust(control_y: Sequence[float], control_x: Sequence[float],
                 treat_y: Sequence[float], treat_x: Sequence[float]) -> CupedResult:
    """CUPED: regress out a pre-experiment covariate X (e.g. last
    week's revenue) from outcome Y. Adjusted Y' = Y - theta*(X - E[X])
    with theta = Cov(Y, X)/Var(X) estimated on pooled data. Unbiased
    for the lift, with variance reduced by roughly corr(Y, X)^2.
    X must be measured before randomisation — that is the caller's
    contract, and the reason CUPED cannot introduce bias."""
    for name, seq in (("control_y", control_y), ("control_x", control_x),
                      ("treat_y", treat_y), ("treat_x", treat_x)):
        if len(seq) < 2:
            raise ValueError(f"{name} needs at least 2 observations")
    if len(control_y) != len(control_x) or len(treat_y) != len(treat_x):
        raise ValueError("Y and X must be paired per unit")
    all_y = list(control_y) + list(treat_y)
    all_x = list(control_x) + list(treat_x)
    mean_x, mean_y = _mean(all_x), _mean(all_y)
    var_x = _variance(all_x)
    if var_x == 0.0:
        raise ValueError("covariate X has zero variance; CUPED is a no-op")
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(all_x, all_y, strict=False)) / len(all_x)
    theta = cov / var_x
    adj_c = [y - theta * (x - mean_x) for y, x in zip(control_y, control_x, strict=False)]
    adj_t = [y - theta * (x - mean_x) for y, x in zip(treat_y, treat_x, strict=False)]
    var_y = _variance(all_y)
    var_adj = _variance(adj_c + adj_t)
    corr = cov / math.sqrt(var_x * var_y) if var_y > 0 else 0.0
    return CupedResult(
        theta=theta,
        adjusted_control_mean=_mean(adj_c),
        adjusted_treatment_mean=_mean(adj_t),
        raw_lift=_mean(treat_y) - _mean(control_y),
        adjusted_lift=_mean(adj_t) - _mean(adj_c),
        variance_reduction=1.0 - var_adj / var_y if var_y > 0 else 0.0,
        correlation=corr)
