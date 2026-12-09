"""True daily high ~ Normal(forecast high + bias, sigma), in °C. Bias and sigma are fitted by maximum likelihood
on which bucket won (interval-censored), over all past resolved days of one series+station."""

from typing import Sequence

import numpy as np
from scipy.optimize import minimize
from scipy.special import ndtr

from pmscan.weather.events import Bucket

BIAS_BOUNDS = (-10.0, 10.0)
SIGMA_BOUNDS = (0.5, 10.0)  # floor: never claim to know the high better than ±0.5 °C
START = (0.0, 1.5)


def to_c(x: float, unit: str) -> float:
    return (x - 32.0) * 5.0 / 9.0 if unit == "F" else x


def bucket_probs(mu_c: float, sigma_c: float, buckets: Sequence[Bucket]) -> list[float]:
    lo = np.array([to_c(b.lo, b.unit) for b in buckets])
    hi = np.array([to_c(b.hi, b.unit) for b in buckets])
    return list(ndtr((hi - mu_c) / sigma_c) - ndtr((lo - mu_c) / sigma_c))


BOUND_TOL = 1e-6


def fit_info(past: list[tuple[float, float, float]]) -> tuple[float, float, bool, bool]:
    """fit, plus whether it converged and whether bias or sigma ended on a bound. An optimizer that never moved
    from the start doesn't count as converged: when every past winner is far from the forecast, each day's
    likelihood is clipped, the surface is flat, and L-BFGS-B reports success at (0, 1.5)."""
    f, lo, hi = (np.array(col, dtype=float) for col in zip(*past))

    def nll(params):
        bias, sigma = params
        p = ndtr((hi - f - bias) / sigma) - ndtr((lo - f - bias) / sigma)
        return -np.sum(np.log(np.maximum(p, 1e-12)))

    res = minimize(nll, START, method="L-BFGS-B", bounds=[BIAS_BOUNDS, SIGMA_BOUNDS])
    bias, sigma = float(res.x[0]), float(res.x[1])
    at_bound = any(abs(v - b) < BOUND_TOL for v, bounds in ((bias, BIAS_BOUNDS), (sigma, SIGMA_BOUNDS)) for b in bounds)
    return bias, sigma, bool(res.success) and res.nit > 0, at_bound


def fit(past: list[tuple[float, float, float]]) -> tuple[float, float]:
    """past = (forecast high °C, winning bucket lo °C, hi °C) per day. Returns (bias, sigma) in °C."""
    bias, sigma, _, _ = fit_info(past)
    return bias, sigma
