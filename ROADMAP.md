# Roadmap

The one place to see where we are. Update it at the end of every work session, on whichever machine you're on. Detail lives in `docs/`; this file only tracks status.

Legend: `[x]` done, `[~]` in progress, `[ ]` not started, `[?]` unknown (needs checking on the PC).

**Last updated:** 2026-12-09 (Mac)

---

## Where we are right now

- Harness fixes are built (21 steps, 302 offline tests). Agent 1's independent review of them is **next**.
- **Nobody has seen a backtest verdict.** Keep it that way until the unseal step in Phase 3.
- State of the forecast download and `data/` on the PC: unknown.

## Next actions (in order)

1. [ ] Paste `docs/handoff/agent1-prompt.md` to Agent 1. It reviews the harness and writes `agent2-prompt.md`.
2. [ ] Read `docs/handoff/04-review-findings.md`. If the verdict is "Fix first", paste `agent2-prompt.md` to Agent 2.
3. [ ] Decide U2, U3, U7 (see Phase 3).
4. [ ] At the PC: `git pull`, `uv sync`, finish the cache download, run `uv run pmscan datacheck`, record the numbers here.

## Blocked / waiting

- Polymarket hosts are unreachable from the school network. Scans need home Wi-Fi or a hotspot.
- `data/` (forecast cache, paper log) does not sync through git. It lives on the PC.

---

## Phase 0: Eligibility

- [ ] Confirm which venue you can legally trade on (polymarket.com bars US-located traders; Polymarket US is separate).
- [ ] List which daily-temperature cities that venue offers (reported for Polymarket US: Austin, Chicago, Los Angeles, Miami, New York, Philadelphia, San Francisco, Seattle; unconfirmed).
- [ ] Write the tradeable city list into the decision log below before reading any per-city numbers.

## Phase 1: Scanner

- [x] Built and run (first full scan 2026-12-08). Findings in the scanner spec, section 17.
- [ ] Second scan at a different time of day from a network that reaches Polymarket.

## Phase 2: Weather edge test, build

- [x] Spec, plan and code: `backtest`, `check`, `score`.
- [x] Harness review by Agent 1 (findings F1-F18): `docs/handoff/01-review-findings.md`.
- [x] Harness fixes by Agent 2, tiers A-C: `docs/handoff/03-implementation-summary.md`.
- [ ] Independent review of those fixes by Agent 1: `docs/handoff/04-review-findings.md`.
- [ ] Any fixes from that review, by Agent 2: `docs/handoff/05-implementation-summary.md`.

## Phase 3: Weather edge test, verdict

- [?] Forecast cache complete on the PC (about 12,000 calls; resumable).
- [ ] `pmscan datacheck` run on the PC; numbers recorded in the log below (early-close days by winning bucket, price-age shares, coverage by month, resolution sources, forecast run used).
- [ ] Decisions made before unsealing:
  - [ ] U2: should the verdict use the week-block range, and a minimum sample?
  - [ ] U3: which dates are reserved as a holdout?
  - [ ] U6: switch NWS CLI events to standard-time days, if `datacheck` finds any?
  - [ ] U7: tradeable city list written down (Phase 0).
  - Later, not blocking: U1 (price-aware v2 rule), U4 (extra downloads), U5 (model v2 ideas).
- [ ] Tag the commit (`harness-v1`).
- [ ] Run `pmscan backtest` once. Read the verdict together with the cost curve and placebo.
- Verdict: _not seen yet_

## Phase 4: Paper trading (only if Phase 3 says promising or unclear)

- [ ] Design doc: frozen rule version, sample size from a power calculation, what to log (ask, depth, timestamps, data age, would-it-fill), comparison to the backtest, kill criteria, no early stopping.
- [ ] Run `pmscan check` daily and `pmscan score` after resolution, for the planned length.
- [ ] Compare paper against backtest on the same measures.

## Phase 5: Small real money (only after Phase 4 holds up)

- [ ] Venue and eligibility confirmed again.
- [ ] Capped amount you can afford to lose entirely; judge fills as well as profit.

---

## Side tracks

**Hypothesis backlog** (`docs/hypotheses.md`, not written yet). Each entry gets its sentence, reference price, entry rule, cost to beat and kill criteria before any data.
- [ ] Day-before forecast vs price (this is the weather test above)
- [ ] How fast prices react after a new forecast run
- [ ] Same-day observed temperatures
- [ ] One candidate each from the sports and crypto shortlist series
- Stop rule: if three hypotheses die, step back and rethink before a fourth.

**Other forecast engines / GPU (optional, only after a baseline verdict).**
- [ ] One-page plan: model, cities, dates, ensemble size, budget cap, pass/fail criteria.
- Rules: initial conditions must be what was available at the time (not ERA5 reanalysis); training data must end before 2026-04-03; compare on log score over identical city-days; reserve the holdout first.
- Rental notes: A100 80GB at about $1.48/hour was the option considered. Shut it down when done.

---

## Decision log

| date | decision | why |
|---|---|---|
| 2026-12-09 | One repo for everything | shared code, docs and history; split only if secrets, heavy GPU dependencies or a different audience appear |
| 2026-12-09 | `AGENTS.md` is the main agent file; `CLAUDE.md` just imports it | works with every agent |
| 2026-12-09 | Rule in `rule.py` stays frozen | tuning after seeing results invalidates the test; changes only as a named v2 |
| 2026-12-09 | Stay blind until the harness is frozen | a verdict seen early can't be unseen |
| 2026-12-09 | No GPU rental until a baseline verdict exists | a better forecast only matters if prices lag forecasts |

## Progress log

| date | machine | what happened |
|---|---|---|
| 2026-12-09 | Mac | Set up AGENTS.md, CLAUDE.md, line endings; Mac env verified (219 tests); Agent 1 review (F1-F18); Agent 2 built 21 steps (302 tests); roadmap created |

## How to keep this useful

- Tick boxes and edit "Where we are right now" at the end of each session. Add a line to the progress log.
- Put anything you learn on the PC (cache size, datacheck numbers) in the progress log, so the Mac sees it after a pull.
- Don't paste results into this file before the unseal step.
