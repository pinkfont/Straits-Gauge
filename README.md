# Straits Gauge

A free, local-first research tool for Singapore's three big banks: **DBS (D05.SI)**, **OCBC (O39.SI)** and **UOB (U11.SI)**.

It measures how the three banks are doing *relative to each other* (relative strength, volatility, beta), checks whether they are moving together or apart (the correlation regime), and sends a short daily report over Telegram.

> **Research signal only, not investment advice.** Straits Gauge v1 is not a pairs-trading strategy and does not place trades.

## Status

| Milestone | What it covers | Status |
|---|---|---|
| 1. Local environment | Python setup, packages, settings, ticker check | ✅ done |
| 2. Data pipeline | Download, cache, validate and update prices | ⏳ |
| 3. Analytics engine | Returns, volatility, beta, correlation, regimes | ⏳ |
| 4. Telegram | Daily report and alerts | ⏳ |
| 5. Backtest | Weekly rotation vs equal-weight benchmark | ⏳ |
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

Run the tests with:

```powershell
pytest
```

## Project layout

```
config/settings.yaml   all tickers, windows, thresholds and costs
.env                   your Telegram token and chat ID (never committed)
data/                  downloaded and generated data (kept local, not committed)
src/straits_gauge/     the application code
tests/                 automated tests
```

## Data source

Prices come from Yahoo Finance through the free `yfinance` library. It is **unofficial**, so it may change, slow down or stop working without notice. Straits Gauge caches everything locally and checks the data before using it.
