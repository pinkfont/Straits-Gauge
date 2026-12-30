# Research memo: does relative strength help you choose between DBS, OCBC and UOB?

**Data:** 4 Jan 2021 to 27 Nov 2026 (1,483 SGX trading days), Yahoo Finance adjusted closes
**Snapshot:** all results are as of 27 Nov 2026; later weekly runs will differ slightly (see the README)
**Code:** this repository; every number below comes from `python -m straits_gauge.main backtest` and `notebooks/`

_Research only, not investment advice. Past backtest results do not predict future returns._

---

## Summary

A weekly rotation that leans towards whichever Singapore bank has the best recent risk-adjusted return (45% / 30% / 25%) **did not beat simply holding one-third of each bank**.

- **Before costs** it roughly tied: +212.9% vs +210.2% over the period.
- **After realistic costs** it finished **14.7 percentage points behind**: +195.0% vs +209.7%.
- **Out of sample (last 12 months)** it was also behind: +29.9% vs +31.7%.
- **All 8 variations behind:** it trailed after costs in every variation of the sensitivity check (gaps of −31.1 to −0.1 points).
- **The ranking itself has no measurable power** to predict the following week (mean rank correlation +0.01, t-stat 0.24).

**Conclusion:** among these three banks, recent relative strength is mostly noise. Straits Gauge stays useful as a **monitor** (data quality, correlation regime, who is leading), but its ranking should not be treated as a trading signal.

---

## 1. Hypothesis

DBS, OCBC and UOB share the same economy, interest-rate cycle and regulator, so they usually move together. When one bank outperforms the other two on a risk-adjusted basis over a month, **does that outperformance tend to continue for the next week** (short-term momentum)? If so, tilting towards the leader should beat an equal-weight hold after costs.

## 2. Data

| | DBS | OCBC | UOB |
|---|---|---|---|
| Total return, dividends reinvested | +293% | +260% | +112% |
| Annualised volatility | 17.2% | 15.9% | 16.3% |
| Worst day | −8.0% (7 Apr 2025) | −6.9% (7 Apr 2025) | −6.3% (7 Apr 2025) |
| Max drawdown | −19.3% (Apr 2025) | −19.2% (Apr 2025) | −20.0% (Nov 2026) |

- **Correlations** of daily returns over the whole period range from 0.70 to 0.73.
- **Data quality:** one gap, 23 Nov 2026, missing for all three banks. It was a Yahoo gap, not an SGX holiday. No other errors or warnings.
- See `data_sources.md` for sources and limitations.

![Growth of 1 SGD](images/price_growth.png)

## 3. How the banks move together

The average 20-day correlation between the three banks has a median of 0.71, but it moves around a lot:

| Regime (20-day average correlation) | Share of days |
|---|---|
| Normal differentiation (0.60–0.85) | 61% |
| Low correlation / divergence (below 0.60) | 27% |
| High sector correlation (above 0.85) | 11% |

- **The regime changes about 23 times a year**, and the median spell lasts only 5 trading days.
- **The sharpest divergence was late 2025**, when the 20-day average briefly turned negative.

![Correlation regime](images/correlation_regime.png)

**The relative-strength ranking is even less stable.** It changed 391 times in 5.8 years, about 67 times a year, and a given ranking typically lasts only **2 trading days**. Over the period, OCBC was ranked Strong on 38% of days, DBS on 34% and UOB on 28%.

## 4. Method

The rule was fixed before any results were seen (details in `methodology.md`):

- **Ranking:** relative strength = 20-day return ÷ 20-day annualised volatility.
- **Signal:** rank the three banks after the close on the last trading day of each week, using data up to that day only.
- **Trade:** on the **next trading day's close**, rebalance to 45% Strong / 30% Neutral / 25% Weak.
- **Benchmark:** one-third in each bank, bought the same day and held.
- **Costs:** 0.10% commission + 0.05% slippage of the value traded, each way.
- **Starting capital:** SGD 100,000, fractional shares.
- **Validation:** results split into full period, in-sample, and the **last 12 months out-of-sample**, plus year-by-year and rolling 12-month views.
- **Robustness:** a sensitivity check with 8 variations fixed in advance.
- **Look-ahead tests:** automated tests confirm that changing future prices never changes an earlier result.

## 5. Results

### Headline

| Period | Portfolio | Total return | CAGR | Volatility | Sharpe | Sortino | Max drawdown |
|---|---|---|---|---|---|---|---|
| Full (5 Feb 2021 – 27 Nov 2026) | **Strategy, after costs** | **+195.0%** | 20.5% | 14.9% | 1.33 | 1.96 | −19.9% |
| | **Benchmark, after costs** | **+209.7%** | 21.5% | 14.7% | 1.40 | 2.08 | −19.0% |
| | Strategy, before costs | +212.9% | 21.7% | 14.9% | 1.40 | 2.07 | −19.6% |
| | Benchmark, before costs | +210.2% | 21.5% | 14.7% | 1.40 | 2.08 | −19.0% |
| In-sample (to 27 Nov 2025) | Strategy / benchmark, after costs | +127.0% / +135.2% | | | 1.25 / 1.31 | | |
| **Out-of-sample (last 12 months)** | Strategy / benchmark, after costs | **+29.9% / +31.7%** | | | 1.68 / 1.82 | | |

![Strategy vs benchmark](images/equity.png)

### Year by year (after costs)

| Year | Strategy | Benchmark | Difference |
|---|---|---|---|
| 2021 (from Feb) | +18.2% | +19.5% | −1.3 |
| 2022 | +14.8% | +12.9% | +1.9 |
| 2023 | +5.8% | +5.5% | +0.4 |
| 2024 | +38.1% | +41.7% | −3.5 |
| 2025 | +20.9% | +22.9% | −2.0 |
| 2026 (to 27 Nov) | +22.9% | +25.0% | −2.0 |

The strategy was behind in 4 of 6 years and ahead in only **40% of rolling 12-month windows**.

![Rolling 12-month difference](images/rolling_12m.png)

### Trading

| | |
|---|---|
| Weekly rebalances | 303 |
| Weeks with a positive return | 61.7% (mostly because the banks rose) |
| Weeks the strategy beat the benchmark | 46.9% |
| Average weekly return | +0.4% |
| Turnover | 328% of the portfolio per year (one-way) |
| Costs paid | SGD 10,090 on SGD 100,000 |

About half the rebalances were small top-ups back to target weights, but they made up only 2% of the value traded. Almost all the cost comes from the ranking genuinely changing.

### Does the ranking predict next week?

The most direct test compares each week's ranking with the ranking of the next week's actual returns (Spearman rank correlation, "information coefficient").

- **302 weeks:** mean **+0.010**, t-stat **0.24**. Positive in 49% of weeks.
- **Verdict:** a coin flip. There is no evidence that the ranking predicts the following week.

![Weekly rank correlation](images/ic_histogram.png)

### Sensitivity check (robustness, not tuning)

| Variation | Gap after costs | Gap before costs | Rebalances | Costs (SGD) |
|---|---|---|---|---|
| **Main rule** (weekly, 20-day, next close, 0.15%) | **−14.7** | +2.6 | 303 | 10,090 |
| Monthly instead of weekly | −1.7 | +5.4 | 69 | 4,119 |
| 60-day lookback | −6.0 | +3.2 | 295 | 5,213 |
| Trade at next open | −25.8 | −8.6 | 303 | 10,107 |
| Only trade when ranking changes | −14.9 | +2.1 | 153 | 9,874 |
| Stronger tilt 60 / 25 / 15 | −23.6 | +15.1 | 303 | 21,867 |
| Double costs (0.30%) | −31.1 | +2.6 | 303 | 19,491 |
| Monthly + 60-day lookback | −0.1 | +4.1 | 68 | 2,449 |

_Gaps are strategy minus benchmark in percentage points, full period._

![Sensitivity](images/sensitivity.png)

- **Before costs:** small positive gaps in 7 of 8 variations, worth under 1% a year even at best. That's too small to tell apart from luck over six years of three stocks.
- **After costs:** behind in **8 of 8**. Trading less (monthly, 60-day) brings the strategy closest, but only to break-even, and its Sharpe ratio is still slightly lower than the benchmark's.
- **Caution:** the last 12 months had already been seen when this table was made, so it is a consistency check, not a fresh test.

## 6. Interpretation

1. **The banks share most of their movement.** What's left over (the differences the ranking reacts to) is small and short-lived, and the ranking flips every couple of days.
2. **Reacting to noise costs money.** Each flip forces a trade. At 0.15% per side and over 300% annual turnover, costs of about 1% a year (CAGR 21.7% before costs vs 20.5% after) swamp a gross edge of about 0.2% a year.
3. **This matches the wider evidence.** Short-term (1-week to 1-month) relative returns between closely related large stocks tend to be noisy or mildly mean-reverting rather than persistent.

## 7. Limitations

- **Small sample:** three stocks and about 300 weekly decisions. Results this close are within the range of luck either way.
- **One market phase:** 2021–2026 was a strong period for Singapore banks (rising interest margins, record dividends). A different phase could behave differently.
- **Data:** Yahoo Finance is unofficial, with at least one known gap. Dividends are treated as reinvested without tax.
- **Execution model:** fractional shares (SGX board lots of 100 are ignored), flat percentage costs, and trades exactly at the close or open with a fixed slippage allowance.
- **Survivorship and selection:** the universe was chosen today.
- **No tuning, by design:** the rule's settings are reasonable defaults, not optimised. A better-looking version could almost certainly be *found* by searching, but that would be overfitting, and this memo deliberately doesn't do it.

## 8. Recommendations and next steps

1. **Use Straits Gauge as a monitor, not a signal.** The data checks, the regime view and the daily snapshot are useful context. Keep the signal's confidence capped and labelled research-only.
2. **Reduce alert noise.** At roughly 67 ranking changes and 23 regime changes a year, those alerts would arrive several times a week. Options: require a change to persist for a few days before alerting, or turn `ranking_alerts` off.
3. **If testing new ideas, register them first.** Write the rule down before running it, keep a fresh hold-out period (for example, from today onward), and compare against this memo's result.
4. **Future extensions** (from the original plan):
   - a wider universe (SG REITs, telcos, the liquid SGX top 30), where ranking strategies have more room to work
   - a cointegration module for the bank spreads
   - volatility targeting
   - earnings-calendar awareness
   - a Streamlit dashboard
   - a paper-trading log to build a live track record

_Research only, not investment advice._
