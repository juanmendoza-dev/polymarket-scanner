import math
import random

import pytest

from conftest import load_fixture
from pmscan.weather.events import Bucket, parse_event
from pmscan.weather.model import bucket_probs, fit, fit_info, to_c

CHICAGO = parse_event(load_fixture("weather/closed_events.json")[0], closed=True)


def test_to_c():
    assert to_c(32.0, "F") == 0.0
    assert to_c(212.0, "F") == pytest.approx(100.0)
    assert to_c(-math.inf, "F") == -math.inf
    assert to_c(13.5, "C") == 13.5


def test_probs_sum_to_one_and_peak_at_mean():
    mu = to_c(52.5, "F")  # middle of the "52-53°F" bucket
    probs = bucket_probs(mu, 1.0, CHICAGO.buckets)
    assert sum(probs) == pytest.approx(1.0)
    assert CHICAGO.buckets[probs.index(max(probs))].label == "52-53°F"


def test_fahrenheit_edges_are_converted():
    b = Bucket("38-39°F", 37.5, 39.5, "F", "t", None)
    lo, hi = to_c(37.5, "F"), to_c(39.5, "F")
    assert bucket_probs((lo + hi) / 2, 0.01, [b])[0] == pytest.approx(1.0)
    assert bucket_probs(hi + 1.0, 0.01, [b])[0] == pytest.approx(0.0, abs=1e-9)


def _synthetic(n, bias, sigma, seed=0):
    rng = random.Random(seed)
    past = []
    for _ in range(n):
        f = rng.uniform(0, 30)
        y = f + bias + rng.gauss(0, sigma)
        whole = math.floor(y + 0.5)  # the market rounds half up
        past.append((f, whole - 0.5, whole + 0.5))
    return past


def test_fit_recovers_bias_and_spread():
    bias, sigma = fit(_synthetic(400, bias=1.0, sigma=1.2))
    assert bias == pytest.approx(1.0, abs=0.2)
    assert sigma == pytest.approx(1.2, abs=0.2)


def test_sigma_floor():
    past = [(float(f), f - 0.5, f + 0.5) for f in range(40)]  # forecast always lands in the winning bucket
    _, sigma = fit(past)
    assert sigma == pytest.approx(0.5)


def test_open_ended_winner_bucket():
    past = [(10.0, -math.inf, 8.5)] * 20 + [(10.0, 8.5, 9.5)] * 20 + [(10.0, 9.5, math.inf)] * 20
    bias, sigma = fit(past)
    assert math.isfinite(bias) and math.isfinite(sigma)


def test_fit_is_fit_info_without_the_flags():
    past = _synthetic(200, bias=-0.7, sigma=1.6, seed=3)
    bias, sigma, converged, at_bound = fit_info(past)
    assert fit(past) == (bias, sigma)
    assert converged and not at_bound


def test_degenerate_history_is_flagged_at_bound():
    past = [(float(f), f - 0.5, f + 0.5) for f in range(40)]  # forecast always in the winning bucket
    bias, sigma, _, at_bound = fit_info(past)
    assert sigma == pytest.approx(0.5) and at_bound
    warm = [(10.0, 14.5, math.inf)] * 40  # winner always 4.5 °C+ above the forecast: bias runs to its bound
    assert fit_info(warm)[0] == pytest.approx(10.0) and fit_info(warm)[3]


def test_flat_likelihood_is_not_converged():
    """Every winner 20 °C above the forecast: all likelihoods clip, the optimizer stays at the start."""
    bias, sigma, converged, _ = fit_info([(10.0, 30.0, math.inf)] * 40)
    assert (bias, sigma) == (0.0, 1.5)
    assert not converged
