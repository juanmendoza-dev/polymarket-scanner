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


def fit(past: list[tuple[float, float, float]]) -> tuple[float, float]:
    """past = (forecast high °C, winning bucket lo °C, hi °C) per day. Returns (bias, sigma) in °C."""
    f, lo, hi = (np.array(col, dtype=float) for col in zip(*past))

    def nll(params):
        bias, sigma = params
        p = ndtr((hi - f - bias) / sigma) - ndtr((lo - f - bias) / sigma)
        return -np.sum(np.log(np.maximum(p, 1e-12)))

    res = minimize(nll, START, method="L-BFGS-B", bounds=[BIAS_BOUNDS, SIGMA_BOUNDS])
    return float(res.x[0]), float(res.x[1])
