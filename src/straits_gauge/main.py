"""Command-line entry point.

Commands:
    python -m straits_gauge.main check            setup check
    python -m straits_gauge.main update           download new prices, validate, store
    python -m straits_gauge.main update --full    re-download all history from scratch
    python -m straits_gauge.main validate         re-check the cached data (no downloading)
    python -m straits_gauge.main import-csv D05.SI prices.csv   manual fallback if Yahoo is down
    python -m straits_gauge.main gauge            today's gauge from the saved data
    python -m straits_gauge.main gauge --date 2025-04-09        the gauge for an earlier day
    python -m straits_gauge.main telegram-test    find your chat ID and send a test message
    python -m straits_gauge.main run              the daily job: update + send new Telegram messages
    python -m straits_gauge.main run --dry-run    show what would be sent, send nothing
    python -m straits_gauge.main backtest         run the backtest, save report + charts
    python -m straits_gauge.main backtest --send  weekly job: update data, log the live paper decision,
                                                  backtest, send the Telegram summary and record backup
    python -m straits_gauge.main live             show the live paper record (logs and sends nothing)
    python -m straits_gauge.main live --restore FILE   put back a record backup downloaded from Telegram

Research only, not investment advice.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from dataclasses import dataclass
from typing import Callable

import pandas as pd

from straits_gauge.config import DEFAULT_ENV, PROJECT_ROOT, ConfigError, Settings, load_secrets, load_settings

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
        line("WARN", "not set yet — only needed for Telegram (see README)")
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
    print(f"RESULT: setup OK ({warnings} warning(s)).")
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


def run_telegram_test(settings: Settings) -> int:
    from straits_gauge import alerts, telegram

    secrets = load_secrets()
    token, chat_id = secrets["TELEGRAM_BOT_TOKEN"], secrets["TELEGRAM_CHAT_ID"]
    problems = telegram.token_problems(token)
    if problems:
        print("The bot token in .env doesn't look right:")
        for p in problems:
            print(f"  - {p}")
        print("Fix it with:  notepad .env   (the line should be TELEGRAM_BOT_TOKEN=123456789:AAE...)")
        return 1
    if chat_id and not telegram.CHAT_ID_PATTERN.match(chat_id.strip()):
        print("TELEGRAM_CHAT_ID in .env isn't a number - ignoring it and looking it up again.")
        chat_id = None
    try:
        bot = telegram.bot_username(token)
        print(f"Token OK - it belongs to the bot @{bot}")
        if not chat_id:
            print("No chat ID in .env yet - looking for your latest message to the bot...")
            chat = telegram.find_chat_id(token)
            if chat is None:
                print(f"No messages found. In Telegram, search for @{bot}, open it, send 'hi',")
                print("then run this again within a few minutes.")
                print(f"If @{bot} is not your Straits Gauge bot, or it's already used by another program")
                print("(like Lastcall), that program takes the messages first: make a new bot with BotFather.")
                return 1
            chat_id = chat.chat_id
            telegram.save_env_value(DEFAULT_ENV, "TELEGRAM_CHAT_ID", chat_id)
            print(f"Found the chat with {chat.name}. Saved TELEGRAM_CHAT_ID to .env.")
        text = (
            "Straits Gauge is connected.\n\n"
            "You'll get the daily DBS / OCBC / UOB gauge here after the SGX close, plus regime, "
            "ranking and data alerts.\n\n" + "Research signal only, not investment advice."
        )
        telegram.send_message(token, chat_id, text)
    except telegram.TelegramError as exc:
        print(f"Telegram error: {exc}")
        return 1
    alerts.log_message(settings, alerts.Message("test", [], text), True)
    print("Test message sent. Check Telegram.")
    return 0


def run_job(settings: Settings, dry_run: bool) -> int:
    """The daily job: update data, then send only what's new."""
    from straits_gauge import alerts, telegram

    tcfg = settings.section("telegram")
    send = None
    if not dry_run and tcfg.get("enabled", True):
        secrets = load_secrets()
        token, chat_id = secrets["TELEGRAM_BOT_TOKEN"], secrets["TELEGRAM_CHAT_ID"]
        if not (token and chat_id) or telegram.token_problems(token) or not telegram.CHAT_ID_PATTERN.match(chat_id.strip()):
            print("Telegram is not set up correctly yet: run  python -m straits_gauge.main telegram-test  first.")
            return 1

        def send(text: str) -> None:
            telegram.send_message(token, chat_id, text)

    result = alerts.run_daily(settings, send)
    code = print_pipeline(result.pipeline, "daily run")
    mode = "DRY RUN - nothing sent" if send is None else "Telegram"
    lines = [f"\n{mode}: {len(result.planned)} new message(s), {result.skipped_duplicates} already sent earlier"]
    if send is None:
        for m in result.planned:
            lines += [f"\n----- [{m.kind}] -----", m.text]
    else:
        lines += [f"  sent: {m.kind}" for m in result.sent]
        lines += [f"  FAILED: {m.kind} - {err} (will retry next run)" for m, err in result.failed]
    text = "\n".join(lines)
    print(text)
    _log(text)
    if result.failed:
        return 1
    return code


def update_live_record(settings: Settings, prices, returns, send_text, send_file, now=None) -> tuple[str, bool]:
    """Weekly job: log the decision, then send the backup file. Returns (summary text, everything OK).

    A problem here is reported but never stops the backtest summary.
    """
    from straits_gauge import alerts, live_record

    summary, problems, failed = "", [], False

    def deliver(msg, sender) -> None:
        nonlocal failed
        if all(k in alerts.already_sent(settings) for k in msg.keys):
            return
        try:
            sender(msg.text)
        except Exception as exc:
            failed = True
            alerts.log_message(settings, msg, False, str(exc), now)
            print(f"Live record: Telegram FAILED: {exc} (will retry next run)")
        else:
            alerts.log_message(settings, msg, True, now=now)

    try:
        up = live_record.update(settings, prices, returns, now)
        problems += up.problems
        for e in up.added:
            print(f"Live record: logged {e['type']} for {e['trade_date']}")
        if up.entries:
            content = live_record.record_path(settings).read_bytes()
            s = live_record.score(settings, up.entries, prices)
            summary = live_record.summary_text(settings, up.entries, s)
            name = f"live_record_{up.entries[-1]['signal_date']}.jsonl"
            deliver(live_record.backup_message(up.entries, summary), lambda text: send_file(name, content, text))
            live_record.save_scoreboard(settings, s)
    except live_record.RecordError as exc:
        problems.append(f"{exc}. Logging has stopped. Download the newest live_record file from this chat, then run: "
                        "python -m straits_gauge.main live --restore FILE")
    except Exception as exc:  # e.g. scoreboard.csv open in Excel
        problems.append(f"{type(exc).__name__}: {exc}")
    if problems:
        print("Live record PROBLEM:\n  " + "\n  ".join(problems))
        deliver(live_record.problem_message(problems, now), send_text)
    return summary, not (problems or failed)


def run_live(settings: Settings, restore: str | None = None) -> int:
    """Show the live paper record, or put a backup back."""
    from straits_gauge import data_loader, live_record

    try:
        if restore:
            count, lost = live_record.restore(settings, restore)
            print(f"Restored {count} lines; the file is complete and unedited.")
            if lost:
                print(f"The lost record had {lost} more line(s) than this copy. Those weeks will be marked as missed.")
        entries = live_record.load(settings)
        if not entries:
            print("No live record yet. The Saturday job starts it.")
            return 0
        prices, _, _ = data_loader.load_processed(settings)
    except live_record.RecordError as exc:
        print(f"Live record problem: {exc}")
        return 1
    except FileNotFoundError as exc:
        print(f"File not found: {exc.filename}")
        return 1
    s = live_record.score(settings, entries, prices)
    print("\n" + live_record.summary_text(settings, entries, s) + "\n")
    print(s.table.to_string(index=False, na_rep="-", float_format=lambda x: f"{x:.4f}"))
    print("\nResearch only, not investment advice.")
    return 0


def run_backtest_cmd(settings: Settings, send: bool, charts: bool = True, sensitivity: bool = True) -> int:
    """Backtest from the saved data; with --send, update data first and send the weekly summary."""
    from straits_gauge import alerts, backtest, data_loader, performance, telegram

    token = chat_id = None
    if send:
        secrets = load_secrets()
        token, chat_id = secrets["TELEGRAM_BOT_TOKEN"], secrets["TELEGRAM_CHAT_ID"]
        if not (token and chat_id) or telegram.token_problems(token):
            print("Telegram is not set up correctly yet: run  python -m straits_gauge.main telegram-test  first.")
            return 1
        pipeline = data_loader.run_update(settings)
        print_pipeline(pipeline, "data update (weekly job)")

    try:
        prices, returns, _ = data_loader.load_processed(settings)
        ohlcv = pd.read_parquet(settings.path("processed_dir") / "ohlcv.parquet")
    except FileNotFoundError:
        print("No processed data yet. Run:  python -m straits_gauge.main update")
        return 1
    live_text, live_ok = "", True
    if send:  # first, so a later failure can't lose this week's decision
        live_text, live_ok = update_live_record(
            settings, prices, returns,
            lambda text: telegram.send_message(token, chat_id, text),
            lambda name, content, text: telegram.send_file(token, chat_id, name, content, text),
        )
    try:
        bt = backtest.run_backtest(prices, returns, settings, ohlcv)
    except ValueError as exc:
        print(f"Cannot run the backtest: {exc}")
        return 1
    rep = performance.build_report(bt, settings)
    if sensitivity:
        from straits_gauge.sensitivity import VARIANTS, run_sensitivity

        print(f"Running the sensitivity check ({len(VARIANTS)} variations)...")
        rep.sensitivity = run_sensitivity(prices, returns, settings, ohlcv)
    out = performance.save_all(rep, settings, charts=charts)
    names = {s.ticker: s.short_name for s in settings.universe}
    text = performance.telegram_text(rep, names, live_text)
    print()
    print(text)
    print(f"\nFull report and charts saved in {out}")
    print("  report.md, summary.json, equity.csv, trades.csv, weights.csv, rankings.csv, rolling_12m.csv,")
    print("  sensitivity.csv,")
    print("  equity.png, drawdown.png, rolling_12m.png, weights.png")

    if not send:
        return 0
    done = 0 if live_ok else 1
    if not settings.section("telegram").get("backtest_alerts", True):
        print("\nbacktest_alerts is off in settings.yaml - summary not sent.")
        return done
    msg = alerts.backtest_message(text, bt.end)
    if all(k in alerts.already_sent(settings) for k in msg.keys):
        print("\nThis week's backtest summary was already sent - not sending again.")
        return done
    try:
        telegram.send_message(token, chat_id, text)
    except telegram.TelegramError as exc:
        alerts.log_message(settings, msg, False, str(exc))
        print(f"\nTelegram FAILED: {exc} (will retry next run)")
        return 1
    alerts.log_message(settings, msg, True)
    print("\nWeekly backtest summary sent to Telegram.")
    return done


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
    sub.add_parser("telegram-test", help="find your Telegram chat ID and send a test message")
    rp = sub.add_parser("run", help="daily job: update data and send new Telegram messages")
    rp.add_argument("--dry-run", action="store_true", help="show the messages without sending them")
    bp = sub.add_parser("backtest", help="run the weekly rotation backtest and save the report and charts")
    bp.add_argument("--send", action="store_true", help="update data first, then send the summary to Telegram")
    bp.add_argument("--no-charts", action="store_true", help="skip the PNG charts")
    bp.add_argument("--no-sensitivity", action="store_true", help="skip the sensitivity check (faster)")
    lp = sub.add_parser("live", help="show the live paper-trading record")
    lp.add_argument("--restore", metavar="FILE", help="put back a record file downloaded from Telegram")
    args = parser.parse_args(argv)

    if args.command == "check":
        return run_check()

    from straits_gauge import data_loader

    settings = load_settings()
    if args.command == "update":
        return print_pipeline(data_loader.run_update(settings, full=args.full), "data update")
    if args.command == "validate":
        return print_pipeline(data_loader.process_cache(settings), "data validation (cached data)")
    if args.command == "telegram-test":
        return run_telegram_test(settings)
    if args.command == "run":
        return run_job(settings, args.dry_run)
    if args.command == "backtest":
        return run_backtest_cmd(settings, args.send, charts=not args.no_charts, sensitivity=not args.no_sensitivity)
    if args.command == "live":
        return run_live(settings, args.restore)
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
