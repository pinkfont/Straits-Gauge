# Straits Gauge

A free, local-first research tool for Singapore's three big banks: **DBS (D05.SI)**, **OCBC (O39.SI)** and **UOB (U11.SI)**.

It measures how the three banks are doing *relative to each other* (relative strength, volatility, beta), checks whether they are moving together or apart (the correlation regime), and sends a short daily report over Telegram.

> **Research signal only, not investment advice.** Straits Gauge v1 is not a pairs-trading strategy and does not place trades.

## Status

| Milestone | What it covers | Status |
|---|---|---|
| 1. Local environment | Python setup, packages, settings, ticker check | ✅ done |
| 2. Data pipeline | Download, cache, validate and update prices | ✅ done |
| 3. Analytics engine | Returns, volatility, beta, correlation, regimes | ✅ done |
| 4. Telegram | Daily report and alerts | ✅ done |
| 5. Backtest | Weekly rotation vs equal-weight benchmark | ✅ done |
| 6. Docs and release | Methodology, research memo, demo | ⏳ |

## Setup (Windows)

You need **Python 3.11 or newer** and **Git**.

```powershell
# 1. Get the code
cd C:\Users\paper
git clone https://github.com/pinkfont/straits-gauge "Straits Gauge"
cd "Straits Gauge"

# 2. Create and switch on a virtual environment (a private box for this project's packages)
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install the packages
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .

# 4. Make your secrets file (fill it in later, at Milestone 4)
copy .env.example .env

# 5. Check everything works
python -m straits_gauge.main check
```

If PowerShell refuses to run `Activate.ps1`, run this once and try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

Every new terminal window needs the virtual environment switched on first: `.venv\Scripts\activate.bat` in Command Prompt, or `.\.venv\Scripts\Activate.ps1` in PowerShell. The prompt then starts with `(.venv)`.

## Daily data update (Milestone 2)

```powershell
python -m straits_gauge.main update          # download new prices, check them, save them
python -m straits_gauge.main update --full   # re-download all history from 2021
python -m straits_gauge.main validate        # re-check the saved data, no downloading
python -m straits_gauge.main import-csv D05.SI my_prices.csv   # fallback if Yahoo is down
```

The first `update` downloads about six years of history (2021 onwards). After that it only fetches the last 10 trading days.

What `update` does:

1. **Download.** Gets daily open, high, low, close, adjusted close and volume for all three banks.
2. **Cache.** Saves one CSV per bank in `data/raw/` (for example `data/raw/D05.SI.csv`).
3. **Clean.** Sorts dates, removes duplicate dates, removes empty "phantom" rows Yahoo sometimes adds on SGX holidays, and ignores today's row if the market hasn't closed yet (SGX closes at 5pm).
4. **Check.** Runs the data-quality checks below.
5. **Align.** Keeps only the dates all three banks traded.
6. **Save.** Writes daily prices and returns to `data/processed/` (Parquet files for the code, CSV copies you can open in Excel, and `metadata.json` with the data date and any warnings).

Every run is also written to `logs/pipeline.log`.

**Adjusted prices and dividends.** The calculations use *Adj Close*, which folds dividends into the price. When a bank pays a dividend, Yahoo rescales all of its past adjusted prices. `update` notices this and re-downloads that bank's full history, so old and new prices always match.

### Data-quality checks

| Check | Level |
|---|---|
| Missing price, or zero/negative price, in the field used for calculations | ERROR |
| Duplicate or out-of-order dates (after cleaning) | ERROR |
| Fewer than 61 trading days of data | ERROR |
| First download for a bank fails | ERROR |
| Missing SGX trading days (judged against the SGX holiday calendar) | WARN |
| Impossible high/low (high below low, open or close) | WARN |
| Zero volume, or a one-day move above 15% | WARN |
| Banks with different trading dates (those dates are dropped) | WARN |
| Data 1–3 trading days behind the last SGX close | WARN |
| Data more than 3 trading days behind (**stale**) | WARN |
| Download fails but cached data exists | WARN |
| Less than 3 years of history | WARN |

**ERROR** means nothing is saved and the previous processed data stays as it was. **WARN** means the data is saved but the problem is reported. From Milestone 4 these become Telegram data alerts.

## Daily gauge (Milestone 3)

```powershell
python -m straits_gauge.main gauge                    # the latest day
python -m straits_gauge.main gauge --date 2025-04-09  # any earlier day
```

`gauge` reads the saved data from `update`, works out every metric below, prints the report, and saves `data/processed/indicators.parquet` (the full daily history of every metric) and `gauge.json` (the latest day).

| Metric | How it's worked out | In plain English |
|---|---|---|
| 5d / 20d / 60d return | P_t / P_(t−n) − 1 | How much the price moved over the last n trading days |
| 20d volatility | std. dev. of the last 20 daily returns × √252 | How bumpy the ride has been, as a yearly figure |
| Relative strength | 20d return ÷ 20d volatility | Return earned per unit of bumpiness; the highest is **Strong**, the lowest is **Weak** |
| 60d beta | Cov(bank, basket) ÷ Var(basket), over 60 days | How much a bank moves when the three-bank average moves 1% |
| 20d / 60d correlation | rolling correlation of daily returns, per pair | +1 = always move together, 0 = unrelated |
| Regime | average of the three 20d correlations | above 0.85 **High sector correlation**, 0.60–0.85 **Normal differentiation**, below 0.60 **Low correlation / divergence** |

Every metric is **trailing**: the value for a day uses only prices up to that day. A test checks that adding or changing later prices never changes an earlier value.

**Signal and confidence.** The signal always leans towards the Strong bank and away from the Weak one. That's the same rule the Milestone 5 backtest tests, so the daily report and the backtest describe the same thing. Confidence stays modest until the backtest shows an edge:

- **Medium**: the regime is Normal on both the 20-day and 60-day windows, *and* the ranking has held for at least 5 trading days (`signal.stable_days_for_medium` in settings).
- **Low**: everything else. The report's "Why" line says which condition failed.

## Telegram (Milestone 4)

### One-time setup

1. In Telegram, message **@BotFather**, send `/newbot`, and follow the steps. It gives you a **token**.
2. Put the token in `.env` (create it with `notepad .env` if it doesn't exist):
   ```
   TELEGRAM_BOT_TOKEN=123456789:ABC...
   TELEGRAM_CHAT_ID=
   ```
   Never paste the token anywhere else. `.env` is ignored by Git.
3. Open your bot in Telegram and send it "hi".
4. Run:
   ```
   python -m straits_gauge.main telegram-test
   ```
   This finds your chat ID, saves it into `.env`, and sends you a test message.

### The daily job

```
python -m straits_gauge.main run            # update data, send whatever is new
python -m straits_gauge.main run --dry-run  # show what would be sent, send nothing
```

| Message | When |
|---|---|
| Daily gauge | Once per new trading day of data |
| Regime alert | The 20-day correlation regime changed since the previous trading day |
| Ranking alert | A bank moved between Strong / Neutral / Weak (with the scores behind it) |
| Data warning / problem | Missing, stale or invalid data, or a failed download |

**No duplicates.** Every message has a key, and a key that was already sent is never sent again. That means:

- running the job twice in a day, or on a weekend, never repeats the daily report;
- live problems (stale data, failed downloads, errors) are sent at most once per day while they last;
- a problem in *old* history (for example one missing day last year) is sent once and then stays quiet.

Every message, including failed sends, is saved in `logs/telegram_sent.jsonl`. A failed send is retried on the next run.

### Running it automatically (Windows)

Double-click `scripts\schedule_windows.bat` once, or run it in Command Prompt. It creates three Windows scheduled tasks:

- **6:30pm** (Mon–Fri): the main run (SGX closes at 5pm)
- **8:30pm** (Mon–Fri): a catch-up in case Yahoo was late. It sends nothing if the 6:30pm run already worked.
- **Saturday 10am**: the weekly backtest summary (Milestone 5).

Each run is written to `logs\scheduled_run.log`. Your laptop must be on and awake at those times. To remove the tasks:

```
schtasks /delete /tn "Straits Gauge 1830" /f
schtasks /delete /tn "Straits Gauge 2030" /f
schtasks /delete /tn "Straits Gauge weekly" /f
```

## Backtest (Milestone 5)

```
python -m straits_gauge.main backtest          # run it on the saved data, save report + charts
python -m straits_gauge.main backtest --send   # weekly job: update data, backtest, send the Telegram summary
```

**The rule.** It's fixed in advance and never tuned on this data:

1. On the last trading day of each week (normally Friday), rank DBS, OCBC and UOB by relative strength (20-day return ÷ 20-day volatility), using only prices up to that day.
2. On the **next trading day**, rebalance at the close to 45% Strong / 30% Neutral / 25% Weak. Set `execution_price: next_open` to trade at the open instead.
3. Hold until next week.

**Benchmark.** One-third in each bank, bought on the same first day and never traded.

**Costs.** 0.10% commission plus 0.05% slippage on every trade, each way, with an optional minimum commission. Every result is shown both **before costs (gross)** and **after costs (net)**.

**Fair testing.**
- **Out-of-sample:** the last 12 months are reported on their own. Nothing in the rule was chosen by looking at them.
- **Walk-forward check:** results are also shown year by year. Each year only used data available at the time, so you can see whether the result is steady or comes from one lucky stretch.

**Sensitivity check (robustness, not tuning).** `backtest` also re-runs the test with 8 variations that were fixed in advance. Each changes one thing from the main rule: monthly instead of weekly, 60-day lookback, trade at the open, only trade when the ranking changes, a stronger 60/25/15 tilt, double costs, and monthly with a 60-day lookback. The table goes into `report.md` and `sensitivity.csv`. None of these replaces the main rule; the point is to check that the conclusion doesn't depend on one setting. Use `--no-sensitivity` to skip it.

**Output** goes to `data/backtests/`:

| File | What's in it |
|---|---|
| `report.md` | the full report: results tables, year by year, trading statistics, latest ranking, limitations |
| `summary.json` | the same numbers, for code or notebooks |
| `equity.csv` | daily portfolio value, strategy and benchmark, gross and net |
| `trades.csv`, `weights.csv`, `rankings.csv` | every trade, the daily weights, every weekly ranking |
| `rolling_12m.csv` | rolling 12-month returns and the difference |
| `sensitivity.csv` | the 8 variations, gross and net |
| `equity.png`, `drawdown.png`, `rolling_12m.png`, `weights.png` | charts |

**Metrics:** total return, CAGR, annualised volatility, Sharpe, Sortino, maximum drawdown, weekly win rate, weeks beating the benchmark, average weekly (trade) return, turnover, number of rebalances, costs paid, realised and unrealised P&L, strategy minus benchmark, and rolling 12-month performance.

**Limitations:**
- Fractional shares are assumed; SGX board lots are ignored.
- Dividends are treated as reinvested, via adjusted prices.
- The three banks were picked today, so there is some survivorship bias.
- Yahoo data can have gaps.
- About six years of weekly data is a short sample.

**Weekly Telegram summary.** `scripts\schedule_windows.bat` also adds a **Saturday 10am** task that runs `backtest --send`. The summary is sent at most once per week.

Run the tests with:

```powershell
pytest
```

## Project layout

```
config/settings.yaml   all tickers, windows, thresholds and costs
.env                   your Telegram token and chat ID (never committed)
data/raw/              one CSV per bank, as downloaded
data/processed/        cleaned, aligned prices and returns
data/backtests/        backtest results (Milestone 5)
logs/                  a record of every update run
src/straits_gauge/     the application code
tests/                 automated tests
```

## Data source

Prices come from Yahoo Finance through the free `yfinance` library. It is **unofficial**, so it may change, slow down or stop working without notice. Straits Gauge caches everything locally and checks the data before using it.
