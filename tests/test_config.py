from pmscan.config import load_config


def test_defaults_load():
    cfg = load_config("config.toml")
    assert cfg["bankroll"]["bet_sizes_usd"] == [20, 50, 100]
    assert cfg["fit"]["max_spread_cents"] == 5.0
    assert cfg["http"]["books_batch_size"] == 100
    assert cfg["http"]["user_agent"].startswith("Mozilla/5.0")
