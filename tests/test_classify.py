from conftest import load_fixture
from pmscan.classify import categorize, kalshi_hint, reference_source, station, top_tags
from pmscan.parse import MarketRow, parse_market


def row(tags=(), title="", question="", series=None, **kw):
    return MarketRow(tags=list(tags), event_title=title, question=question, series_slug=series, **kw)


def weather_row():
    return parse_market(load_fixture("weather_markets.json")[0])


def test_weather_fixture():
    r = weather_row()
    assert categorize(r) == "weather-daily-temp"
    assert "METAR" in reference_source("weather-daily-temp")
    assert station(r) == "KORD"


def test_weather_by_title_without_series():
    assert categorize(row(title="Highest temperature in Tokyo on December 9?")) == "weather-daily-temp"
    assert categorize(row(tags=["weather"], title="Will it snow in NYC?")) == "weather-other"


def test_station_from_description_when_no_url():
    r = row(description="highest temperature reported at Tokyo Haneda (RJTT) in routine METAR reports")
    assert station(r) == "RJTT"
    assert station(row()) is None


def test_soccer_before_sports():
    assert categorize(row(tags=["sports", "epl"])) == "sports-soccer"
    assert categorize(row(tags=["nba"])) == "sports-other"
    assert reference_source("sports-soccer") == reference_source("sports-other")


def test_college_football_is_sports():
    assert categorize(row(tags=["cfb", "ncaaf"])) == "sports-other"
    assert categorize(row(tags=["football"])) == "sports-other"


def test_crypto_shortterm():
    r = row(tags=["crypto"], question="Bitcoin Up or Down - December 7, 3:15PM-3:30PM ET")
    assert categorize(r) == "crypto-shortterm"
    assert categorize(row(tags=["bitcoin"], question="BTC above 100k?")) == "crypto"
    assert categorize(row(tags=["crypto"], question="Bitcoin Up or Down on December 8?")) == "crypto"


def test_economics():
    assert categorize(row(tags=["fed"])) == "economics"
    assert kalshi_hint("economics") is True
    assert kalshi_hint("sports-other") is False


def test_politics_split():
    assert categorize(row(tags=["politics", "elections"])) == "politics-elections"
    assert categorize(row(tags=["politics"])) == "politics"


def test_fallback():
    r = row(question="Will it happen?")
    assert categorize(r) == "other"
    assert reference_source("other") == "none"


def test_case_insensitive():
    assert categorize(row(tags=["NBA"])) == "sports-other"


def test_top_tags_counts():
    rows = [row(tags=["a", "b"]), row(tags=["a"]), row(tags=[])]
    assert top_tags(rows, 1) == [("a", 2)]
