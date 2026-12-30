# Methodology

How Straits Gauge turns daily prices for DBS, OCBC and UOB into a daily gauge, alerts and a backtest, and the rules it follows to avoid fooling itself.

For each formula, the plain-English meaning comes first.

---

## 1. Data pipeline

```
Yahoo Finance ──► raw cache (data/raw/*.csv) ──► clean ──► validate ──► align ──► processed (data/processed/)
                        ▲                                      │
                manual CSV import                     ERROR → stop, keep previous files
```

| Step | What happens |
|---|---|
| Download | Daily open, high, low, close, adjusted close, volume, dividends and splits from 1 Jan 2021. After the first run, only the last 10 trading days are re-downloaded (to pick up late corrections). |
| Re-adjustment check | When a bank goes ex-dividend, Yahoo rescales all its past adjusted prices. The pipeline compares the adjustment factor (Adj Close ÷ Close) on the overlapping days, and re-downloads the full history if it changed. A plain price correction on one day changes Close and Adj Close together, so it's merged normally. |
| Unfinished days | A bar dated after the latest completed SGX session (close at 5pm SGT) is never stored, because its prices are still moving. |
| Clean | Sort dates, drop duplicate dates, drop empty rows, drop zero-volume "phantom" rows on SGX holidays. |
| Validate | See section 2. |
| Align | Keep only dates on which all three banks have data. |
| Store | Wide price and return tables plus long OHLCV in Parquet, CSV copies, and `metadata.json`. Writes are atomic: temp file, then swap. |

**Price field.** Adjusted close for every bank, so dividends count as reinvested. If any bank lacks a complete adjusted close, the plain close is used for **all three**, so the comparison stays like-for-like, and a warning is raised.

## 2. Data-quality checks

Checks run against the **SGX (XSES) trading calendar** from `pandas_market_calendars`, so public holidays are never mistaken for missing data.

| Level | Meaning | Checks |
|---|---|---|
| **ERROR** | Data can't be trusted. Nothing downstream runs, and the previous processed files stay untouched. | blank or non-positive price in the field used; duplicate or unsorted dates after cleaning; fewer than 61 rows; no data at all for a bank |
| **WARN** | Reported, but the data is still used. | missing SGX trading days; rows on SGX holidays; impossible high/low; zero or negative volume; one-day move above 15%; banks with different dates; data 1–3 trading days behind (not current) or more than 3 behind (**stale**); failed download with cached data available; less than 3 years of history |

## 3. Metrics

Every metric is **trailing**: the value for day *t* uses only prices up to and including day *t*. A window that isn't full yet gives a blank, never a guess. No full-sample means or standard deviations are used anywhere in a signal.

| Metric | Plain English | Formula |
|---|---|---|
| Daily return | How much the price moved since yesterday | R<sub>t</sub> = P<sub>t</sub> / P<sub>t−1</sub> − 1 |
| *n*-day return (5, 20, 60) | How much it moved over the last *n* trading days | P<sub>t</sub> / P<sub>t−n</sub> − 1 |
| 20-day volatility | How bumpy the last month was, as a yearly figure | stdev(R<sub>t−19..t</sub>) × √252 |
| Relative strength (RS) | Return earned per unit of bumpiness | 20-day return ÷ 20-day volatility |
| 60-day beta | How much a bank moves when the three-bank average moves 1% | Cov(R<sub>bank</sub>, R<sub>basket</sub>) ÷ Var(R<sub>basket</sub>) over 60 days, where basket = simple average of the three daily returns |
| 20d / 60d correlation | How closely two banks move together (+1 always together, 0 unrelated) | rolling Pearson correlation of daily returns, per pair, and the average of the three pairs |

A property worth knowing: the three betas to an equal-weight basket always average exactly 1. The tests check this.

## 4. Regime

The regime comes from the **average of the three pairwise 20-day correlations**:

| Average correlation | Regime | Interpretation |
|---|---|---|
| above 0.85 | High sector correlation | Banks moving together; relative signals less reliable |
| 0.60 to 0.85 | Normal differentiation | Stock-specific differences may be meaningful |
| below 0.60 | Low correlation / divergence | Investigate drivers; treat signals cautiously |

The 60-day regime is also shown. When the two disagree, the report flags that the regime may be shifting. The thresholds are starting defaults in `config/settings.yaml`, not fitted values.

## 5. Ranking and signal

- **Ranking:** highest RS = **Strong**, lowest = **Weak**, middle = **Neutral**.
- **Signal:** lean towards Strong and away from Weak. It's the same rule the backtest tests, so the daily report and the backtest describe the same thing.
- **Confidence** is deliberately capped while there is no demonstrated edge:
  - **Medium**: the regime is Normal on both the 20-day and 60-day windows, *and* the ranking has held for at least 5 trading days.
  - **Low**: everything else. The report's "Why" line names the failed condition.
  - **High** is never given.

## 6. Telegram messages

| Message | Sent when | Duplicate key |
|---|---|---|
| Daily gauge | a new trading day of data exists | `daily:<data date>` |
| Regime alert | 20-day regime differs from the last daily report sent | `regime:<date>:<regime>` |
| Ranking alert | any bank moved between Strong / Neutral / Weak since the last daily report sent | `ranking:<date>:<order>` |
| Data warning or problem | a new data issue | live problems: once per calendar day; problems in old history: once ever |
| Weekly backtest | Saturday job | `backtest:<ISO year-week>` |
| Live record backup | the live record gained an entry | `live_record:<lines>:<fingerprint>` |
| Live record problem | the record is missing or damaged, or a decision couldn't be logged | once per calendar day per problem |

The last report sent is normally the previous trading day. If days were missed, the comparison goes back to the last report that arrived, so a change during the gap still alerts. A change that reversed within the gap does not.

A key that was sent successfully is never sent again. Every message, including failed sends, is logged to `logs/telegram_sent.jsonl`, and a failed send is retried on the next run. Every message is labelled research-only.

## 7. Backtest

**Rule** (fixed before any results were seen):

1. On the last trading day of each week (normally Friday; Thursday if Friday is an SGX holiday), rank the banks by RS using data up to that day's close.
2. On the **next trading day**, rebalance at the **close** to 45% Strong / 30% Neutral / 25% Weak. `next_open` uses the dividend-adjusted open instead.
3. Hold until the next weekly rebalance. Every week trades back to target weights, even if the ranking is unchanged.

**Benchmark:** one-third in each bank, bought on the strategy's first trading day and never traded.

**Accounting:** SGD 100,000 starting cash. The simulation tracks positions, cash, the value of every trade, costs, realised P&L (average-cost method) and unrealised P&L. Costs are paid out of the portfolio: target weights are scaled down so cash never goes negative.

**Costs:** commission 0.10% + slippage 0.05% of the value traded, each way, with an optional minimum commission per trade. Results are always reported **gross** (no costs) and **net**.

**Metrics:**

| Metric | Definition |
|---|---|
| Total return | V<sub>end</sub> / V<sub>start</sub> − 1 |
| CAGR | (1 + total return)<sup>1/years</sup> − 1, using calendar years |
| Volatility | stdev(daily returns) × √252 |
| Sharpe | mean daily excess return × 252 ÷ volatility (risk-free rate 0% by default) |
| Sortino | as Sharpe, but dividing by downside deviation: √mean(min(excess, 0)²) × √252 |
| Maximum drawdown | worst drop from a previous peak |
| Weekly win rate | share of weekly holding periods with a positive return |
| Weeks beating benchmark | share of weekly holding periods where the strategy beat the benchmark |
| Average trade return | mean return per weekly holding period |
| Turnover | one-way value traded ÷ average portfolio value, per year, excluding the first purchase |
| Rolling 12 months | 252-trading-day returns of strategy and benchmark, and their difference |

## 8. Guarding against look-ahead and overfitting

| Risk | Control |
|---|---|
| Using tomorrow's data today | Rolling windows only; signals use data through *t* and trade at *t+1*. Tests truncate the data, and separately multiply future prices by 3, and check that no earlier metric, ranking or equity value changes. |
| Trading on unfinished prices | Bars before the 5pm SGX close are never stored. |
| Tuning to the sample | Lookback, weights, thresholds and costs were set before the backtest ran. Nothing is fitted. |
| One lucky period | Results are split into full period, in-sample, and **last 12 months out-of-sample**, plus a **year-by-year walk-forward table** and rolling 12-month windows. |
| Conclusion depends on one setting | A **sensitivity check** with 8 variations fixed in advance (section 9). |
| Ignoring costs | Gross and net are always shown side by side. |

## 9. Sensitivity check

Each variation changes one setting from the main rule. None of them replaces it.

1. Main rule (weekly, 20-day, next close, 0.15% per side)
2. Monthly instead of weekly
3. 60-day lookback (return and volatility) instead of 20
4. Trade at the next open instead of the close
5. Only trade when the ranking changes (no top-up trades)
6. Stronger tilt: 60 / 25 / 15
7. Double costs (0.30% per side)
8. Monthly + 60-day lookback

The last 12 months had already been seen when this list was made, so its out-of-sample column is a consistency check, not a clean test.

## 10. Live paper record

The main rule, run forward with SGD 100,000 of pretend money. Unlike the backtest, nobody has seen these prices when the decision is written down.

- **Logging:** the Saturday job records the ranking and weights before anything else it does. A decision must be logged before **noon** on the day it trades; after that the week is marked **missed**, the old holdings stay, and it is never filled in. Noon rather than 5pm allows for SGX half-days.
- **Frozen rule:** weights, windows and costs are copied into the first entry. Later changes to `settings.yaml` don't affect a running record.
- **Scoring:** the same simulation and costs as section 7, from the first trade. Only decisions are stored; scores are recalculated from prices, since dividends rescale adjusted prices.
- **Integrity:** each entry holds a fingerprint of itself and the one before, so edits, removals and reordering are detected. This catches accidents and casual edits. It isn't independent proof of the dates, because the record is private and the clock is the laptop's own.
- **Backup:** the full file is sent to Telegram whenever it gains an entry. If the record goes missing or is damaged, logging stops and an alert is sent. To recover, download the newest file and run `python -m straits_gauge.main live --restore FILE`. Weeks not in that copy are marked missed.
- **Files:** `data/live_record/record.jsonl` (the record) and `scoreboard.csv` (one row per week). Neither is committed.

About 52 decisions a year on three similar banks is too few to prove much either way.

## 11. Tests

`pytest` runs 150+ tests on synthetic data generated on real SGX trading days, with fake Yahoo and Telegram services, so it needs no network. Covered:

- formulas for every metric, including the beta property above
- no look-ahead, by truncation and by a future shock
- calendar handling, including Good Friday and unfinished weeks
- cleaning and the incremental and re-adjustment logic
- every data-quality rule
- regime boundaries and confidence rules
- duplicate suppression and retries for Telegram
- exact cost and P&L accounting in the backtest

_Research only, not investment advice._
