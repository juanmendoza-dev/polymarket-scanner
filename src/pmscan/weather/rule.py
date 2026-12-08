"""The betting rule, frozen before any results (spec: "The rule"). Don't tune these after seeing results."""

ENTRY_HOUR = 18  # city-local, on the day before the target day
RUN_LEAD_HOURS = 8  # forecast run must have started at least this long before entry
MIN_PAST_DAYS = 30  # resolved days needed before a city-station gets probabilities
SUM_MIN, SUM_MAX = 0.90, 1.10  # bucket mids must sum inside this, else quotes are missing/stale
ADDED_COST = 0.02  # half the 4c spread seen in the scan
ADDED_COST_ALT = 0.04  # the stress case reported next to the verdict
FEE_RATE = 0.01  # weather taker fee
MIN_EDGE = 0.03
MIN_PRICE, MAX_PRICE = 0.05, 0.95
STAKE = 2.0
