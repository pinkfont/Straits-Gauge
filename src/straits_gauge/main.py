"""Command-line entry point.

Milestone 1 command:
    python -m straits_gauge.main check

Later milestones add commands here (update, report, backtest).
"""

from __future__ import annotations

import argparse
import importlib
import sys
from dataclasses import dataclass
from typing import Callable

import pandas as pd

from straits_gauge.config import ConfigError, Settings, load_secrets, load_settings

REQUIRED_PACKAGES = [
    ("pandas", "pandas"),
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("statsmodels", "statsmodels"),
    ("matplotlib", "matplotlib"),
    ("yfinance", "yfinance"),
    ("pandas_market_calendars", "pandas_market_calendars"),
    ("pyarrow", "pyarrow"),
    ("PyYAML", "yaml"),
    ("python-dotenv", "dotenv"),
    ("requests", "requests"),
    ("pytest", "pytest"),
]


@dataclass
class TickerCheck:
    ticker: str
    ok: bool
    rows: int = 0
    last_date: str = "-"
    last_close: float | None = None
    currency: str = "?"
    has_adj_close: bool = False
    error: str = ""


def fetch_recent(ticker: str) -> tuple[pd.DataFrame, str]:
    """Download the last ~10 trading days for one ticker. Returns (prices, currency)."""
    import logging

    import yfinance as yf

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # we report errors ourselves
    t = yf.Ticker(ticker)
    df = t.history(period="1mo", interval="1d", auto_adjust=False)
    try:
        currency = t.fast_info["currency"] or "?"
    except Exception:
        currency = "?"
    return df, currency


def check_ticker(ticker: str, fetch: Callable[[str], tuple[pd.DataFrame, str]] = fetch_recent) -> TickerCheck:
    try:
        df, currency = fetch(ticker)
    except Exception as exc:  # network errors, rate limits, Yahoo changes
        return TickerCheck(ticker=ticker, ok=False, error=f"{type(exc).__name__}: {exc}")
    if df is None or df.empty:
        return TickerCheck(ticker=ticker, ok=False, error="no rows returned (wrong ticker, or Yahoo Finance unreachable)")
    last = df.index.max()
    return TickerCheck(
        ticker=ticker,
        ok=True,
        rows=len(df),
        last_date=pd.Timestamp(last).strftime("%Y-%m-%d"),
        last_close=float(df["Close"].iloc[-1]),
        currency=currency,
        has_adj_close="Adj Close" in df.columns,
    )


def run_check(
    settings: Settings | None = None,
    fetch: Callable[[str], tuple[pd.DataFrame, str]] = fetch_recent,
) -> int:
    failures = 0
    warnings = 0

    def line(status: str, msg: str) -> None:
        print(f"  [{status}] {msg}")

    print("\nSTRAITS GAUGE — setup check\n")

    print("1. Python")
    v = sys.version_info
    if v >= (3, 11):
        line("PASS", f"Python {v.major}.{v.minor}.{v.micro}")
    else:
        line("FAIL", f"Python {v.major}.{v.minor} found; 3.11 or newer is needed")
        failures += 1

    print("\n2. Packages")
    missing = []
    for label, module in REQUIRED_PACKAGES:
        try:
            importlib.import_module(module)
        except ImportError:
            missing.append(label)
    if missing:
        line("FAIL", "missing: " + ", ".join(missing) + "  ->  run: pip install -r requirements.txt")
        failures += 1
    else:
        line("PASS", f"all {len(REQUIRED_PACKAGES)} packages installed")

    print("\n3. Settings (config/settings.yaml)")
    if settings is None:
        try:
            settings = load_settings()
        except ConfigError as exc:
            line("FAIL", str(exc))
            failures += 1
    if settings is not None:
        line("PASS", f"loaded; universe = {', '.join(settings.tickers)}")

    print("\n4. Telegram secrets (.env)")
    secrets = load_secrets()
    if all(secrets.values()):
        line("PASS", "bot token and chat ID found")
    else:
        line("WARN", "not set yet — fine for now, needed in Milestone 4")
        warnings += 1

    print("\n5. Tickers resolve on Yahoo Finance")
    if settings is None:
        line("SKIP", "settings did not load")
    elif "yfinance" in missing:
        line("SKIP", "yfinance not installed")
    else:
        for stock in settings.universe:
            r = check_ticker(stock.ticker, fetch)
            if not r.ok:
                line("FAIL", f"{stock.ticker} ({stock.short_name}): {r.error}")
                failures += 1
                continue
            notes = []
            if r.currency != settings.section("data")["currency"]:
                notes.append(f"currency is {r.currency}, expected SGD")
            if not r.has_adj_close:
                notes.append("no Adj Close column — will fall back to Close")
            status = "WARN" if notes else "PASS"
            warnings += bool(notes)
            line(
                status,
                f"{stock.ticker} ({stock.short_name}): {r.rows} rows, last {r.last_date}, "
                f"close {r.last_close:.2f} {r.currency}" + (f"  — {'; '.join(notes)}" if notes else ""),
            )

    print("\n" + "-" * 50)
    if failures:
        print(f"RESULT: {failures} problem(s) to fix, {warnings} warning(s).")
        return 1
    print(f"RESULT: Milestone 1 setup OK ({warnings} warning(s)).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="straits_gauge", description="Straits Gauge (research only)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="check Python, packages, settings and that the tickers resolve")
    args = parser.parse_args(argv)

    if args.command == "check":
        return run_check()
    return 2


if __name__ == "__main__":
    sys.exit(main())
