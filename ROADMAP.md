# Roadmap

The one place to see where we are. Update it at the end of every work session, on whichever machine you're on. Detail lives in `docs/`; this file only tracks status.

Legend: `[x]` done, `[~]` in progress, `[ ]` not started, `[?]` unknown (needs checking on the PC).

**Last updated:** 2026-12-11 (Mac)

---

## Where we are right now

- PC prep is done: 312 tests green on Windows, forecast cache complete, `datacheck` run (numbers under Phase 3).
- What's left before the one backtest run is yours: look at the datacheck flags, decide U2, U3, U6 and U7, tag.
- **No backtest verdict was seen in the prep session.** Keep it that way until the unseal step in Phase 3.
- Research harness is built and has been reviewed twice (reviews 07 and 09, fixes in 08 and 10). 427 tests green on the Mac. Synthetic data only; nothing is wired to real data yet. **Pause harness work**; it is ahead of the data. Round 3 (doc 10) has no independent re-check yet and the Windows run is still to do.
- **Recommended order:** (1) Phase 0 venue check, it decides the tradeable city list; (2) read the datacheck flags and settle U2, U3, U6, U7; (3) tag and run the backtest once. Then decide what is next from the verdict.
- `data/backtest.log` (4 KB, 2026-12-07 23:52) exists on the PC from before the harness fixes. Not opened; it may contain old results.

## Next actions (in order)

1. [ ] Read the three datacheck flags under Phase 3 (resolution sources, flagged station events, unpriced days).
2. [ ] Decide U2, U3, U6, U7 (see Phase 3).
3. [ ] Tag `harness-v1`, run `pmscan backtest` once.
4. [ ] Approve or change the proposed kill criteria for H2-H6 in `docs/hypotheses.md`.
5. [ ] Clean up: delete remote branches `research-harness-work` and `automation-track-work` (merged / empty); on the PC run `gwt drop research-harness`.
6. [ ] Phase 0 first (was item 7): check for a Polymarket US read-only API and scan both venues to compare competitiveness. Doesn't touch the backtest, so it doesn't break blindness. Gives the tradeable city list for U7.
7. [~] Research harness (paused): reviews and fixes done through `docs/handoff/10-implementation-summary.md`. Before real data touches it: Agent 1 short re-check of doc 10 (`docs/handoff/agent1-prompt.md` is the old prompt, update it first), `uv run pytest` on the PC (spawn, file locks, pipes never ran on Windows), and you choose the holdout shape (tail, or interleaved with 7+ embargo days) and `max_quote_age` / `costs` (each family keeps its first trial's values; 90 min is a placeholder).
8. [ ] Later: fix the holdout split with `fix_split` before the H4 calibration study; second scan at a clearly different hour.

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
- [x] Handoff prompt for the next review: (prompt deleted after use).
- [x] Agent 1's review of the fixes (R1-R9): no leak, rule and model untouched, but two test problems would turn the suite red on Windows. `docs/handoff/04-review-findings.md`.
- [x] Agent 2's fixes for review 04: golden test tolerates optimizer noise (1e-5 on fitted values, picks exact), datacheck test writes a path Windows TOML can read, held-back summary drops the bet count, tests for N4/N7/N15/N27 and an early-close day in the leak test, price-file holes shown in summary and datacheck. 312 tests. R3 (price-file fallback) waits for datacheck. `docs/handoff/05-implementation-summary.md`.

**PC prep (2026-12-09)**
- [x] Tests green on Windows, forecast download finished, `datacheck` run, stayed blind (prompt deleted after use).

---

## Phase 0: polymarket or polymarket us

- [ ] Confirm which venue you can legally trade on (polymarket.com bars US-located traders; Polymarket US is separate).
- [ ] List which daily-temperature cities that venue offers (reported for Polymarket US: Austin, Chicago, Los Angeles, Miami, New York, Philadelphia, San Francisco, Seattle; unconfirmed).
- [ ] Write the tradeable city list into the decision log below before reading any per-city numbers.
- [ ] **Compare the two venues' competitiveness.** So far everything (scanner, backtest, `check`) reads Polymarket international only (`gamma-api` / `clob.polymarket.com`, set in `src/pmscan/http.py`). Nothing has looked at Polymarket US (docs: `docs.polymarket.us`). The two may have separate liquidity pools, so an edge that exists on one may not exist on the other.
  - [ ] Find out whether Polymarket US has a public, read-only market-data API (no keys, no wallet). If it needs an account or keys, stop and ask the user.
  - [ ] Add a US client beside `gamma.py` / `clob.py`; the venue becomes a parameter, not a copy of the pipeline. Read-only only.
  - [ ] Scan both at the same time of day. Compare per venue: number of markets, spreads, book depth, volume, and daily-temperature coverage (which cities).
  - [ ] Write down what "more competitive" means before looking (for example median spread and depth at the touch for the same kind of market), so the comparison can't be tuned afterwards.
  - [ ] Any strategy verdict gets reported per venue. A profit on international data doesn't carry over to US; the US venue has no history yet, so it would start with paper trading.

## Phase 1: Scanner

- [x] Built and run (first full scan 2026-12-08). Findings in the scanner spec, section 17.
- [~] Second scan ran 2026-12-09 22:12 UTC on the PC, but that's only about 2 hours off the first one's time of day (00:00 UTC). Still needs a scan at a clearly different hour. 125,343 markets listed; it warned that 34,868 passed the prefilter. Output in `data/2026-12-09T2212Z/`, not reviewed yet.

## Phase 2: Weather edge test, build

- [x] Spec, plan and code: `backtest`, `check`, `score`.
- [x] Harness review by Agent 1 (findings F1-F18): `docs/handoff/01-review-findings.md`.
- [x] Harness fixes by Agent 2, tiers A-C: `docs/handoff/03-implementation-summary.md`.
- [x] Independent review of those fixes by Agent 1: `docs/handoff/04-review-findings.md`.
- [x] Any fixes from that review, by Agent 2: `docs/handoff/05-implementation-summary.md`.
- [x] `uv run pytest` green on the PC (Windows): 312 passed, 2026-12-09.

## Phase 3: test strat - does it work??? (backtesting)

- [x] Forecast cache complete on the PC: 11,837 city-days, 11,819 ok, 18 with no run at source, 0 failed (2,013 calls on 2026-12-09). All price files cached.
- [x] `pmscan datacheck` run on the PC (2026-12-09). Full report: `data/datacheck.md` on the PC.
  - Not downloaded: 0 forecast runs, 0 price files. Series with no events file: none. "seriesSlug differs": none, so R3 isn't needed.
  - Funnel: 14,429 raw events, 12,085 city-days. No station 248, station not found 0 (no row), no single winner 3, arch twin 45, buckets not contiguous 2, closed at or before entry 1, no run at source 18. 11,818 with a forecast high; 1,535 of those warm-up; 11,531 fully priced; 264 of the priced with mids outside 0.90-1.10.
  - Coverage (city-days / forecast ok / prices ok): Apr 1,300/1,271/1,075; May 1,513/1,482/1,404; Jun 1,452/1,405/1,400; Jul 1,517/1,486/1,481; Aug 1,519/1,488/1,486; Sep 1,470/1,439/1,438; Oct 1,519/1,488/1,488; Nov 1,470/1,440/1,440; Dec 325/319/319.
  - Early closes the old filter dropped (lowest/middle/top bucket won): 2/2/356 of 360 (99% top), against 156/11,088/593 of 11,837 (5% top) for all days.
  - Price age at entry, median 1.0h. Over 1h/3h/6h: 6.4%/1.8%/0.7% (mid 5c or more, 44,821 buckets); 6.3%/1.7%/0.7% (all 128,519).
  - Price files with holes: 288 of 11,837 (1,490 buckets).
  - Forecast run used: primary 11,773, -6h fallback 44, -12h fallback 1.
  - **Flag 1, resolution sources:** no `nws-cli`, but 48 series changed source. By month (metar/other/wunderground): Apr 0/114/1,186; May 0/128/1,435; Jun 0/120/1,332; Jul 0/124/1,393; Aug 0/493/1,026; Sep 0/1,440/30; Oct 432/1,065/22; Nov 1,440/30/0; Dec 319/6/0. Typical series: wunderground Apr-Aug, "other" Aug-Oct, metar Oct-Dec. What "other" is hasn't been checked.
  - **Flag 2, stations:** most series have 60-61 events whose text doesn't contain the station code, about the same as their count of "other"-source events (overlap not checked). Denver moved KBKF to KDEN on 10-23; Paris LFPG to LFPB on 04-19; Taipei RCTP to RCSS on 04-05. Hong Kong has no station (249 events).
  - **Flag 3, unpriced days aren't random:** 287 days with no price at entry won lowest/middle/top 6/231/50 (17% top), against 155/11,070/593 (5% top) for all days with a price file. The backtest doesn't score them. 274 of the 287 are in April and May; how many would have been warm-up days anyway wasn't computed.
- [ ] Decisions made before unsealing:
  - [ ] U2: should the verdict use the week-block range, and a minimum sample?
  - [ ] U3: which dates are reserved as a holdout?
  - [ ] U6: switch NWS CLI events to standard-time days, if `datacheck` finds any? (It found no `nws-cli` events.)
  - [ ] U7: tradeable city list written down (Phase 0).
  - Later, not blocking: U1 (price-aware v2 rule), U4 (extra downloads), U5 (model v2 ideas).
- [ ] Tag the commit (`harness-v1`).
- [ ] Run `pmscan backtest` once. Read the verdict together with the cost curve and placebo.
- Verdict: _not seen yet_

## Phase 4: Paper trading (only if Phase 3 says promising or unclear)

- [x] Design doc written (`docs/paper-test-design.md`): frozen rule version, sample size from a power calculation, what to log (ask, depth, timestamps, data age, would-it-fill), comparison to the backtest, kill criteria, no early stopping.
- [ ] Run `pmscan check` daily and `pmscan score` after resolution, for the planned length.
- [ ] Compare paper against backtest on the same measures.

## Phase 5: Small real money (only after Phase 4 holds up)

- [ ] Venue and eligibility confirmed again.
- [ ] Capped amount you can afford to lose entirely; judge fills as well as profit.

---

## Side tracks

**Hypothesis backlog** (`docs/hypotheses.md`, written: H1-H6 and the stop rule; kill criteria for H2-H6 wait for the user's approval). Each entry gets its sentence, reference price, entry rule, cost to beat and kill criteria before any data.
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
- [x] Research harness skeleton (synthetic data only, `src/pmscan/research/`): costs, lookahead guard, placebo, cost curve. Not wired to real data or the CLI.
- [x] Automatic trial log (append-only, hash chain, Bonferroni/BH bars).
- [x] Sealed holdout code (no split fixed for real data yet), physically out of reach of any search loop. Only the user unlocks it, and a final candidate is tested on it once.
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
| 2026-12-09 | Placebo shuffles signals within date, not outcomes | an outcome shuffle makes cheap buys look profitable |
| 2026-12-09 | Trial log append-only with hash chain; holdout behind a hand-made unlock file | stops the search loop from burning or editing its own record |
| 2026-12-09 | Golden test compares fitted values within 1e-5; picks, days and prices stay exact | optimizer noise across machines measured at about 1e-7; the closest pick margin in the golden worlds is 6.7e-4 |
| 2026-12-09 | Price-file holes are shown, not gating; R3 fallback only if datacheck shows mismatches | whether holes should block the verdict is the user's call; no point coding a fallback for a case that may not exist |
| 2026-12-10 | Compare Polymarket US and international before trusting any strategy; report results per venue | all work so far reads international only; separate pools may mean different competition, so a strategy can pay on one and not the other |

## Progress log

| date | machine | what happened |
|---|---|---|
| 2026-12-07 | PC (assumed) | Scanner and weather edge test specs, plans and code built |
| 2026-12-08 | PC (assumed) | First full scan; tuning from its results |
| 2026-12-09 | Mac | Set up AGENTS.md, CLAUDE.md, line endings; Mac env verified (219 tests); Agent 1 review (F1-F18); Agent 2 built 21 steps (302 tests); roadmap created |
| 2026-12-09 | Mac | Agent 1 review 04 (R1-R9, fix first for test reasons); Agent 2 fixed R1, R2, R4, R5, R6, R8 (312 tests). Mutation check: only the intended changes; frozen files and golden JSON unchanged. No cache on the Mac, so datacheck and R3 wait for the PC |
| 2026-12-09 | PC | Research docs and research-harness skeleton built on branch `research-harness-work` (366 tests, mutation check all caught) |
| 2026-12-10 | Mac | Merged `research-harness-work` into main (`--no-ff`), 366 tests green. `automation-track-work` had nothing ahead. Still blind |
| 2026-12-10 | Mac | Agent 0 wrote the Agent 1 prompt for the research harness review (`docs/handoff/agent1-prompt.md`). Still blind |
| 2026-12-10 | Mac | Noticed the scanner only covers international Polymarket; added a venue-comparison plan to Phase 0. Nothing run yet |
| 2026-12-11 | Mac | Harness rounds 2 and 3 done: Agent 1 review 09 ("fix first": skewed-payoff p-value, `max_quote_age` loophole, 6 important), Agent 2 fixes in doc 10 (427 tests, merged via `fix09-work`). Still blind. Harness paused; Phase 0 and the datacheck decisions come first |
| 2026-12-09 | PC | Blind prep session: pytest green on Windows (312). Cache started at 9,953 forecast files; download finished (2,013 calls, exit 0). datacheck run, numbers under Phase 3. Second scan finished. No backtest, verdict not seen |

## How to keep this useful

- Tick boxes and edit "Where we are right now" at the end of each session. Add a line to the progress log.
- Put anything you learn on the PC (cache size, datacheck numbers) in the progress log, so the Mac sees it after a pull.
- Don't paste results into this file before the unseal step.
