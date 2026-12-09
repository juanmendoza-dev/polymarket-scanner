import pytest

from pmscan.weather.rule import choose, cost_per_share, settle, sum_ok


def test_cost_is_mid_plus_added_plus_fee_at_that_price():
    assert cost_per_share(0.50, 0.02) == pytest.approx(0.52 + 0.01 * 0.52 * 0.48)
    assert cost_per_share(0.50, 0.04) == pytest.approx(0.54 + 0.01 * 0.54 * 0.46)
    assert cost_per_share(0.30, 0.0, fee_rate=0.05) == pytest.approx(0.30 + 0.05 * 0.30 * 0.70)


def _prob_for_edge(price, edge, added=0.02):
    return cost_per_share(price, added) + edge


def test_edge_below_3c_is_no_bet():
    assert choose([_prob_for_edge(0.5, 0.029)], [0.5], 0.02) is None


def test_edge_of_3c_bets():
    assert choose([_prob_for_edge(0.5, 0.0301)], [0.5], 0.02) == 0


def test_price_outside_5_to_95c_is_no_bet():
    assert choose([_prob_for_edge(0.04, 0.10)], [0.04], 0.02) is None
    assert choose([_prob_for_edge(0.96, 0.03)], [0.96], 0.02) is None
    assert choose([_prob_for_edge(0.05, 0.05)], [0.05], 0.02) == 0


def test_picks_largest_edge():
    prices = [0.2, 0.4, 0.3]
    probs = [_prob_for_edge(0.2, 0.04), _prob_for_edge(0.4, 0.08), _prob_for_edge(0.3, 0.05)]
    assert choose(probs, prices, 0.02) == 1


def test_exact_tie_goes_to_the_lower_bucket():
    """Pins what the frozen rule already does: max() keeps the first of equal edges. Same price and probability
    at index 1 and 3, so the two edges are the same float."""
    prices = [0.2, 0.3, 0.2, 0.3]
    probs = [0.1, 0.5, 0.1, 0.5]
    assert choose(probs, prices, 0.02) == 1


def test_largest_edge_outside_price_range_means_no_bet():
    """The rule takes the single largest edge, then checks it; it doesn't fall back to the runner-up."""
    prices = [0.03, 0.4]
    probs = [_prob_for_edge(0.03, 0.10), _prob_for_edge(0.4, 0.05)]
    assert choose(probs, prices, 0.02) is None


def test_settle():
    assert settle(0.5, True) == pytest.approx(2.0)
    assert settle(0.5, False) == pytest.approx(-2.0)
    assert settle(0.25, True, stake=1.0) == pytest.approx(3.0)


def test_sum_ok():
    assert not sum_ok([0.5, 0.39])
    assert sum_ok([0.5, 0.4])
    assert sum_ok([0.5, 0.6])
    assert not sum_ok([0.5, 0.61])
    assert not sum_ok([0.5, None])
