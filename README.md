# Straits Gauge

A free, local research tool for Singapore's three big banks: **DBS (D05.SI)**, **OCBC (O39.SI)** and **UOB (U11.SI)**.

Every trading day it downloads and checks prices, measures how the three banks are doing **relative to each other** (relative strength, volatility, beta), tracks whether they are moving together or apart (the **correlation regime**), and sends a short report and alerts over **Telegram**. It also backtests a simple rotation rule against just holding all three, and is honest about the result.

> **Research only, not investment advice.** Straits Gauge does not place trades. Every message it sends is labelled research-only.

---

## The finding

**Question:** does leaning towards the bank with the best recent risk-adjusted return beat holding one-third of each?

**Rule:** a weekly rotation, 45% Strong / 30% Neutral / 25% Weak, traded the next day, with 0.15% costs per side. Period: Feb 2021 to Nov 2026.

| | Strategy | Hold all three | Gap |
|---|---|---|---|
| Before costs | +212.9% | +210.2% | +2.6 pts |
| **After costs** | **+195.0%** | **+209.7%** | **−14.7 pts** |
| Last 12 months, out-of-sample, after costs | +29.9% | +31.7% | −1.7 pts |

![Strategy vs benchmark](docs/images/equity.png)

- **Behind after costs in all 8 variations** of a sensitivity check fixed in advance: monthly rebalancing, 60-day lookback, trading at the open, and more.
- **The ranking doesn't predict the next week:** mean rank correlation with next week's returns is +0.01 (t = 0.24).
- **Snapshot date:** these figures are as of 27 Nov 2026. In the 26 Dec 2026 weekly run, 7 of the 8 variations were behind after costs, including the main rule (−13.5 pts); monthly + 60-day was +1.3 pts, too small to count as evidence of an edge.
- **Conclusion:** among these three closely linked banks, short-term relative strength is mostly noise, and acting on it just pays costs. Straits Gauge is useful as a **monitor**, not as a trading signal.

The full write-up is in **[docs/research_memo.md](docs/research_memo.md)**.

---

## What it does

| Feature | Details |
|---|---|
| **Data pipeline** | Yahoo Finance daily prices from 2021, cached locally. Incremental updates, automatic re-download after dividend re-adjustments, manual CSV fallback. |
| **Data-quality checks** | Against the SGX holiday calendar: missing days, stale data, bad prices, impossible highs and lows, extreme moves, alignment. Errors stop everything; warnings are reported. |
| **Analytics** | 5/20/60-day returns, 20-day volatility, relative strength (return ÷ volatility), 60-day beta to the bank basket, 20/60-day pairwise correlations. All trailing, with no look-ahead. |
| **Regime** | High (above 0.85), Normal (0.60–0.85) or Low (below 0.60) average correlation, with what each means. |
| **Daily gauge** | A plain-text report with a ranking, a research signal and deliberately modest confidence. |
| **Telegram** | Daily report, plus regime, ranking and data alerts. No duplicates; every message logged; failed sends retried. |
| **Backtest** | Weekly rotation vs equal-weight hold: costs, gross and net, out-of-sample, year by year, rolling 12 months, sensitivity check, charts. |
| **Live paper record** | Logs the rule's decision each Saturday before its result is known, then scores it against equal-weight hold. Pretend money only; kept on the laptop, with a backup file sent to Telegram. |
| **Automation** | Windows scheduled tasks: weekdays 6:30pm (plus an 8:30pm catch-up) and Saturday 10am. |

Everything is free: no paid data, APIs or subscriptions.

---

## Quick start (Windows)

You need **Python 3.11+** and **Git**.

```powershell
git clone https://github.com/pinkfont/Straits-Gauge
cd Straits-Gauge

py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1          # Command Prompt: .venv\Scripts\activate.bat
pip install -r requirements.txt
pip install -e .

python -m straits_gauge.main check     # Python, packages, settings, tickers on Yahoo
python -m straits_gauge.main update    # download and check about six years of prices
python -m straits_gauge.main gauge     # today's gauge
python -m straits_gauge.main backtest  # backtest report and charts in data\backtests\
python -m pytest                       # 150+ tests, offline
```

- If PowerShell blocks `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.
- Each new terminal needs the virtual environment switched on again; the prompt starts with `(.venv)`.

On macOS or Linux, use `python3 -m venv .venv` and `source .venv/bin/activate`.

### Telegram (optional)

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token it gives you.
2. Create `.env` in the project folder (`notepad .env`) containing:
   ```
   TELEGRAM_BOT_TOKEN=123456789:AAE...your token
   TELEGRAM_CHAT_ID=
   ```
3. Open your new bot in Telegram and send it "hi".
4. Run `python -m straits_gauge.main telegram-test`. It finds your chat ID, saves it, and sends a test message.

### Run it automatically (Windows)

```
scripts\schedule_windows.bat
```

This creates three scheduled tasks:
- **Weekdays 6:30pm:** the daily run.
- **Weekdays 8:30pm:** a catch-up, which sends nothing if 6:30pm worked.
- **Saturday 10am:** the live paper record's decision, then the weekly backtest summary.

The laptop must be on, awake and signed in, but it can be on battery. If the 8:30pm or Saturday run is missed, it starts when the laptop is back. Logs go to `logs\`.

---

## Commands

| Command | What it does |
|---|---|
| `check` | Setup check |
| `update [--full]` | Download new prices, clean, check, save (`--full` re-downloads everything) |
| `validate` | Re-check the saved data without downloading |
| `import-csv TICKER FILE` | Load one bank's prices from your own CSV (fallback if Yahoo is down) |
| `gauge [--date YYYY-MM-DD]` | Print the gauge for the latest or an earlier day |
| `telegram-test` | Find your chat ID and send a test message |
| `run [--dry-run]` | Daily job: update, then send new Telegram messages (`--dry-run` shows them without sending) |
| `backtest [--send] [--no-sensitivity]` | Backtest, report and charts; `--send` updates the data, logs the live paper decision and sends the weekly summary |
| `live [--restore FILE]` | Show the live paper record; `--restore` puts back a backup downloaded from Telegram |

All commands start with `python -m straits_gauge.main`.

All thresholds, windows, weights and costs live in **`config/settings.yaml`**. Each is a starting default, not an optimised value.

---

## How it works

```
Yahoo Finance ─► data/raw ─► clean ─► validate ─► align ─► data/processed
                                         │                      │
                                  ERROR: stop             indicators ─► regime ─► signals ─► report ─► Telegram
                                  WARN:  alert                   │
                                                              backtest ─► performance ─► sensitivity ─► data/backtests
```

| Module | Role |
|---|---|
| `data_loader.py` | download, cache, incremental update, clean, align, store |
| `data_quality.py` | SGX-calendar checks, ERROR/WARN report |
| `indicators.py` | rolling returns, volatility, relative strength, beta, correlations |
| `regime.py` | correlation regime |
| `signals.py` | ranking, signal, confidence, daily gauge values |
| `report.py` | daily report text |
| `telegram.py`, `alerts.py` | sending, duplicate suppression, message log |
| `backtest.py` | weekly rotation and benchmark simulation |
| `performance.py` | metrics, out-of-sample, year by year, report, charts |
| `sensitivity.py` | robustness check |
| `live_record.py` | live paper-trading record: log, score, check, restore |
| `main.py` | command line |

Details, including every formula and the rules against look-ahead and overfitting, are in **[docs/methodology.md](docs/methodology.md)**.

## Repository layout

```
config/settings.yaml      all settings
src/straits_gauge/        the package (modules above)
tests/                    offline tests (fake Yahoo and Telegram, real SGX calendar)
notebooks/                01 data exploration, 02 correlation analysis, 03 backtest analysis
docs/                     methodology, data sources, research memo, demo walkthrough, images
scripts/                  Windows scheduled-task scripts
data/                     raw, processed, backtest and live-record output (local only, not committed)
logs/                     run logs and the Telegram message log (local only)
```

## Documentation

- **[Research memo](docs/research_memo.md):** hypothesis, method, results, limitations, next steps
- **[Methodology](docs/methodology.md):** pipeline, checks, formulas, regime, signal, backtest, validation
- **[Data sources](docs/data_sources.md):** Yahoo Finance, the SGX calendar, known gaps, survivorship
- **[Demo walkthrough](docs/demo.md):** a 5-minute script for showing the project
- **Notebooks:** [01 data exploration](notebooks/01_data_exploration.ipynb), [02 correlation analysis](notebooks/02_correlation_analysis.ipynb), [03 backtest analysis](notebooks/03_backtest_analysis.ipynb)

## v1 acceptance criteria

- [x] Download and locally cache daily data for all three banks
- [x] Detect and report missing, stale or invalid data
- [x] Calculate all rolling metrics without look-ahead bias (tested)
- [x] Produce a daily Telegram report
- [x] Send correlation-regime alerts
- [x] Run a weekly relative-strength backtest
- [x] Show net-of-cost performance against an equal-weight benchmark
- [x] Reproduce results from a clean checkout using these instructions
- [x] Run without paid services or paid data

## Limitations

- **Data:** Yahoo Finance is free but unofficial and can have gaps (23 Nov 2026 is missing).
- **Backtest simplifications:** fractional shares, flat percentage costs, dividends reinvested without tax.
- **Small sample:** three stocks and about six years. The universe was chosen today, so there is some survivorship bias.
- **Scheduling:** runs on a laptop, so reports arrive late, and some days are skipped, if it's off or asleep.

See the research memo for the full list and recommended next steps.

## Credits

Built by [pinkfont](https://github.com/pinkfont), with Claude (Anthropic) as an AI coding assistant.

## Disclaimer

Straits Gauge is a student research project. Nothing it produces is investment advice, a recommendation, or an offer to buy or sell any security. Past backtest results do not predict future returns.
