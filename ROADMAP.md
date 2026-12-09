# Roadmap

The one place to see where we are. Update it at the end of every work session, on whichever machine you're on. Detail lives in `docs/`; this file only tracks status.

Legend: `[x]` done, `[~]` in progress, `[ ]` not started, `[?]` unknown (needs checking on the PC).

**Last updated:** 2026-12-09 (Mac)

---

## Where we are right now

- Harness fixes are built and reviewed twice. Review 04 said "fix first" for test and Windows reasons only; those fixes are in (`docs/handoff/05-implementation-summary.md`, 312 offline tests green on the Mac).
- The harness is ready for the PC: tests green there, `datacheck`, the U decisions, then the one backtest run.
- **Nobody has seen a backtest verdict.** Keep it that way until the unseal step in Phase 3.
- State of the forecast download and `data/` on the PC: unknown.

## Next actions (in order)

0. [~] PC prep session prompt written: `docs/handoff/pc-prep-prompt.md` (pytest, finish the download, `datacheck`, stay blind). Not yet run.
1. [ ] At the PC: `git pull`, `uv sync`, `uv run pytest`. It must be green there (the real test of the Windows and golden-tolerance fixes).
2. [ ] At the PC: finish the cache download, run `uv run pmscan datacheck`, record the numbers here (list in Phase 3). If "seriesSlug differs" isn't "none", R3's price-file fallback (step 7 in `agent2-prompt.md`) comes first.
3. [ ] Decide U2, U3, U6, U7 (see Phase 3).
4. [ ] Tag `harness-v1`, run `pmscan backtest` once.

## Blocked / waiting

- Polymarket hosts are unreachable from the school network. Scans need home Wi-Fi or a hotspot.
- `data/` (forecast cache, paper log) does not sync through git. It lives on the PC.

---

## Done so far

**Scanner (2026-12-07 to 12-08)**
- [x] Design spec with verified API facts, metric definitions and the roadmap.
- [x] Implementation plan and the build: Gamma and CLOB clients, pipeline, metrics, filters, classification, report, CLI.
- [x] First full scan (2026-12-08): about 118,700 markets listed, whole scan about 10 minutes.
- [x] Tuning after the first run (liquidity prefilter, 5-95c mid band, short-term crypto excluded from the shortlist, recurrence scores). Details in spec section 17.
- [x] Report fixes: can't widen the scan-time prefilter, flags incomplete scans, CSVs readable in Excel.

**Weather edge test, build (2026-12-07)**
- [x] Spec (approved) and plan: do free ECMWF forecasts beat daily-high temperature prices?
- [x] Events download and cache, station lookup, resumable forecast download (one request at a time because of Open-Meteo 429s), entry-time prices.
- [x] Model (normal around forecast + bias, fitted per city and station), the frozen betting rule, the backtest and its summary with a date-clustered bootstrap and the spec's verdict table.
- [x] `pmscan check` (tomorrow's markets vs live books, append-only paper log) and `pmscan score`.
- [x] README section on running the test and reading the verdict.

**Project setup and sync (2026-12-09)**
- [x] Fixed the GitHub account problem (pushes were going out as the wrong account; `juanmendoza-dev` is now active).
- [x] `AGENTS.md` (main agent file), `CLAUDE.md` (imports it), `.gitattributes` for Mac/Windows line endings, VS Code workspace file.
- [x] Mac environment working: `uv sync`, tests green. Documented the macOS hidden `.pth` fix and the school-network block in `AGENTS.md`.
- [x] `docs/next-steps.md`: checklist for the PC and a fallback-niche template.
- [x] This roadmap.

**Research and decisions (2026-12-09)**
- [x] Eligibility research: polymarket.com bars US-located traders; Polymarket US lists far fewer weather cities. Cities unconfirmed (still open in Phase 0).
- [x] GPU thinking: where it could fit, A100 80GB vs 5090, cost shape. Parked until a baseline verdict (see Side tracks).
- [x] How a backtest, paper test and small live test fit together, and the gates for trusting a backtest.

**Harness review and fixes (2026-12-09)**
- [x] Agent 1's blind review: 18 findings, two critical (cost model vs real ask prices; early-close filter that selected on the outcome). `docs/handoff/01-review-findings.md`.
- [x] Agent 2's fixes, 21 steps in tiers A-C: golden test, independent leak tests (all 15 mutations caught), outcome-dependent filter removed, no-verdict-on-incomplete-data, `pmscan datacheck`, cost curve, placebo, calibration, engine seam. 302 offline tests green; rule and model math untouched. `docs/handoff/03-implementation-summary.md`.
- [x] Handoff prompt for the next review: `docs/handoff/agent1-prompt.md`.
- [x] Agent 1's review of the fixes (R1-R9): no leak, rule and model untouched, but two test problems would turn the suite red on Windows. `docs/handoff/04-review-findings.md`.
- [x] Agent 2's fixes for review 04: golden test tolerates optimizer noise (1e-5 on fitted values, picks exact), datacheck test writes a path Windows TOML can read, held-back summary drops the bet count, tests for N4/N7/N15/N27 and an early-close day in the leak test, price-file holes shown in summary and datacheck. 312 tests. R3 (price-file fallback) waits for datacheck. `docs/handoff/05-implementation-summary.md`.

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
- [x] Independent review of those fixes by Agent 1: `docs/handoff/04-review-findings.md`.
- [x] Any fixes from that review, by Agent 2: `docs/handoff/05-implementation-summary.md`.
- [ ] `uv run pytest` green on the PC (Windows).

## Phase 3: Weather edge test, verdict

- [?] Forecast cache complete on the PC (about 12,000 calls; resumable).
- [ ] `pmscan datacheck` run on the PC; numbers recorded in the log below (early-close days by winning bucket, price-age shares, coverage by month, price files with holes and unpriced days by winning bucket, resolution sources, forecast run used, the "seriesSlug differs" line, and the "station not found" / "no station" / "no single winner" funnel rows).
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

**Research funnel** (finding strategies at scale without fooling ourselves). Not started; depends on the weather harness as its prototype.
- [ ] Calibration study on historical resolved Polymarket prices (by category, price level, time to resolution), with a multiple-testing correction. Tests many "strategies" in one analysis.
- [ ] Research harness: a strategy is one function; costs, leak checks, trial log and holdout are built in.
- [ ] Automatic trial log; the number of trials feeds the significance bar.
- [ ] Sealed holdout, physically out of reach of any search loop. Only the user unlocks it, and a final candidate is tested on it once.
- Rules: every idea starts with a written reason the edge should exist; live forward data (paper trading) is the final holdout; expect most ideas to die.

**Automation** (stages, in order; each stage waits for the one before it).
1. [ ] Scheduled data collection: scans, price snapshots, forecast downloads. Needs an always-on machine (the PC or a small cloud server) and a network that reaches Polymarket.
2. [ ] Scheduled daily `pmscan check` and `pmscan score`, only after a verdict says paper trading is worth it. One canonical place for `data/`.
3. [ ] Scheduled reports and notifications.
4. [ ] Agents that propose and test hypotheses, only under code-enforced guardrails: trials logged automatically, holdout unreachable, frozen rules not editable, nothing promoted to paper trading without the user's approval.
5. [ ] Automated order placement: not planned. Would need confirmed venue and eligibility, hard loss limits, position caps, a kill switch and monitoring, and only after a strategy survives paper trading.

---

## Decision log

| date | decision | why |
|---|---|---|
| 2026-12-09 | One repo for everything | shared code, docs and history; split only if secrets, heavy GPU dependencies or a different audience appear |
| 2026-12-09 | `AGENTS.md` is the main agent file; `CLAUDE.md` just imports it | works with every agent |
| 2026-12-09 | Rule in `rule.py` stays frozen | tuning after seeing results invalidates the test; changes only as a named v2 |
| 2026-12-09 | Stay blind until the harness is frozen | a verdict seen early can't be unseen |
| 2026-12-09 | No GPU rental until a baseline verdict exists | a better forecast only matters if prices lag forecasts |
| 2026-12-09 | Search many ideas only with a trial log and a sealed holdout | testing thousands of strategies on the same data guarantees false winners; live forward data is the one holdout that can't be burned |
| 2026-12-09 | No automated order placement for now | project is read-only on purpose; needs eligibility, risk limits and a kill switch first |
| 2026-12-09 | Golden test compares fitted values within 1e-5; picks, days and prices stay exact | optimizer noise across machines measured at about 1e-7; the closest pick margin in the golden worlds is 6.7e-4 |
| 2026-12-09 | Price-file holes are shown, not gating; R3 fallback only if datacheck shows mismatches | whether holes should block the verdict is the user's call; no point coding a fallback for a case that may not exist |

## Progress log

| date | machine | what happened |
|---|---|---|
| 2026-12-07 | PC (assumed) | Scanner and weather edge test specs, plans and code built |
| 2026-12-08 | PC (assumed) | First full scan; tuning from its results |
| 2026-12-09 | Mac | Set up AGENTS.md, CLAUDE.md, line endings; Mac env verified (219 tests); Agent 1 review (F1-F18); Agent 2 built 21 steps (302 tests); roadmap created |
| 2026-12-09 | Mac | Agent 1 review 04 (R1-R9, fix first for test reasons); Agent 2 fixed R1, R2, R4, R5, R6, R8 (312 tests). Mutation check: only the intended changes; frozen files and golden JSON unchanged. No cache on the Mac, so datacheck and R3 wait for the PC |

## How to keep this useful

- Tick boxes and edit "Where we are right now" at the end of each session. Add a line to the progress log.
- Put anything you learn on the PC (cache size, datacheck numbers) in the progress log, so the Mac sees it after a pull.
- Don't paste results into this file before the unseal step.
