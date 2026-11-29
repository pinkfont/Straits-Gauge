"""Command-line entry point.

Commands:
    python -m straits_gauge.main check            Milestone 1: setup check
    python -m straits_gauge.main update           Milestone 2: download new prices, validate, store
    python -m straits_gauge.main update --full    re-download all history from scratch
    python -m straits_gauge.main validate         re-check the cached data (no downloading)
    python -m straits_gauge.main import-csv D05.SI prices.csv   manual fallback if Yahoo is down
    python -m straits_gauge.main gauge            Milestone 3: today's gauge from the saved data
    python -m straits_gauge.main gauge --date 2025-04-09        the gauge for an earlier day

Later milestones add more commands (report, backtest).
"""

from __future__ import annotations

import argparse
import importlib
import sys
from dataclasses import dataclass
from typing import Callable

import pandas as pd

from straits_gauge.config import PROJECT_ROOT, ConfigError, Settings, load_secrets, load_settings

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


def print_pipeline(result, title: str) -> int:
    """Print the outcome of update/validate and append it to logs/pipeline.log."""
    lines = [f"STRAITS GAUGE - {title}", ""]
    if result.updates:
        lines.append("Downloads")
        lines += [f"  {u}" for u in result.updates]
        lines.append("")
    lines.append("Data checks")
    if not result.report.issues:
        lines.append("  [PASS] no problems found")
    lines += [f"  {i}" for i in result.report.issues]
    lines.append("")
    lines.append("-" * 50)
    if result.ok:
        lines.append(
            f"RESULT: OK - {result.rows} trading days ({result.first_date} to {result.last_date}), "
            f"using {result.price_field}, {len(result.report.warnings)} warning(s)."
        )
        lines.append("Saved to data/processed/ (prices, returns, ohlcv, metadata.json)")
        code = 0
    else:
        lines.append(
            f"RESULT: STOPPED - {len(result.report.errors)} error(s). "
            "Nothing was saved; the previous processed data is unchanged."
        )
        code = 1
    text = "\n".join(lines)
    print("\n" + text)
    _log(text)
    return code


def _log(text: str) -> None:
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    stamp = pd.Timestamp.now(tz="Asia/Singapore").strftime("%Y-%m-%d %H:%M:%S SGT")
    with (log_dir / "pipeline.log").open("a", encoding="utf-8") as f:
        f.write(f"\n===== {stamp} =====\n{text}\n")


def run_gauge(settings: Settings, date: str | None = None) -> int:
    """Compute every rolling metric, save them, and print the gauge for one day."""
    import json
    import math

    from straits_gauge import data_loader, indicators, report, signals

    try:
        prices, returns, meta = data_loader.load_processed(settings)
    except FileNotFoundError:
        print("No processed data yet. Run:  python -m straits_gauge.main update")
        return 1
    ind = indicators.compute(prices, returns, settings)
    try:
        g = signals.build_gauge(ind, settings, date=date, meta=meta)
    except ValueError as exc:
        print(f"Cannot build the gauge: {exc}")
        return 1

    def clean(o):
        if isinstance(o, float) and math.isnan(o):
            return None
        if isinstance(o, dict):
            return {str(k): clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [clean(v) for v in o]
        return o

    out = settings.path("processed_dir")
    ind.to_frame().to_parquet(out / "indicators.parquet")
    if date is None:
        (out / "gauge.json").write_text(json.dumps(clean(g.to_dict()), indent=2), encoding="utf-8")
    print()
    print(report.format_gauge(g))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="straits_gauge", description="Straits Gauge (research only)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="check Python, packages, settings and that the tickers resolve")
    up = sub.add_parser("update", help="download new prices, validate them and save processed data")
    up.add_argument("--full", action="store_true", help="ignore the cache and re-download all history")
    sub.add_parser("validate", help="re-check the cached data without downloading")
    imp = sub.add_parser("import-csv", help="load one bank's prices from your own CSV file")
    imp.add_argument("ticker", help="e.g. D05.SI")
    imp.add_argument("csv", help="path to the CSV file")
    gp = sub.add_parser("gauge", help="compute the rolling metrics and show the daily gauge")
    gp.add_argument("--date", help="show an earlier day, e.g. 2025-04-09 (default: latest)")
    args = parser.parse_args(argv)

    if args.command == "check":
        return run_check()

    from straits_gauge import data_loader

    settings = load_settings()
    if args.command == "update":
        return print_pipeline(data_loader.run_update(settings, full=args.full), "data update")
    if args.command == "validate":
        return print_pipeline(data_loader.process_cache(settings), "data validation (cached data)")
    if args.command == "gauge":
        return run_gauge(settings, args.date)
    if args.command == "import-csv":
        if args.ticker not in settings.tickers:
            print(f"Unknown ticker {args.ticker}. Choose one of: {', '.join(settings.tickers)}")
            return 2
        res = data_loader.PipelineResult()
        res.updates.append(data_loader.import_csv(args.ticker, args.csv, settings))
        return print_pipeline(data_loader.process_cache(settings, result=res), "CSV import")
    return 2


if __name__ == "__main__":
    sys.exit(main())
