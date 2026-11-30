"""Milestone 2 data pipeline: download, cache, clean, align, validate, store.

Flow for `python -m straits_gauge.main update`:

1. Download    - full history the first time, then only the last few trading
                 days on each run (incremental update).
2. Raw cache   - one CSV per bank in data/raw/, e.g. data/raw/D05.SI.csv.
                 Readable in Excel; never edited by hand.
3. Clean       - sort dates, drop duplicate dates, drop "phantom" rows Yahoo
                 sometimes adds on SGX holidays, drop today's row if the
                 market hasn't closed yet.
4. Validate    - data_quality.py. Any ERROR stops here and the previous
                 processed files are left untouched.
5. Align       - keep only dates all three banks traded.
6. Processed   - data/processed/prices.parquet   (one price column per bank)
                 data/processed/returns.parquet  (daily simple returns)
                 data/processed/ohlcv.parquet    (all fields, long format)
                 plus CSV copies of prices/returns and metadata.json.

Why incremental updates sometimes re-download everything: "Adj Close" is
adjusted backwards for dividends. When a bank goes ex-dividend, Yahoo rescales
ALL its past adjusted prices. If the newly downloaded overlap doesn't match the
cached prices, we re-download that bank's full history so the series stays
consistent.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from straits_gauge.config import Settings
from straits_gauge.data_quality import (
    SGT,
    WARN,
    QualityReport,
    fmt_dates,
    latest_completed_session,
    to_sgt,
    trading_days,
    validate,
)

RAW_COLUMNS = ["open", "high", "low", "close", "adj_close", "volume", "dividends", "splits"]

# Yahoo / yfinance column names -> our names (also used for manual CSV import)
COLUMN_MAP = {
    "date": "date",
    "datetime": "date",
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "adj close": "adj_close",
    "adj_close": "adj_close",
    "adjclose": "adj_close",
    "volume": "volume",
    "dividends": "dividends",
    "stock splits": "splits",
    "splits": "splits",
}

FIELD_TO_COLUMN = {"Adj Close": "adj_close", "Close": "close", "adj_close": "adj_close", "close": "close"}

# A download function takes (ticker, start, end) and returns a DataFrame like yfinance's.
Fetcher = Callable[[str, pd.Timestamp, pd.Timestamp], pd.DataFrame]

ADJ_TOLERANCE = 1e-4  # 0.01% - bigger differences in the overlap mean history was re-adjusted

log = logging.getLogger("straits_gauge")


# --------------------------------------------------------------------------
# Downloading
# --------------------------------------------------------------------------


def yahoo_fetch(ticker: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Daily OHLCV from Yahoo Finance. `end` is exclusive."""
    import yfinance as yf

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    return yf.Ticker(ticker).history(
        start=pd.Timestamp(start).strftime("%Y-%m-%d"),
        end=pd.Timestamp(end).strftime("%Y-%m-%d"),
        interval="1d",
        auto_adjust=False,  # keep both Close and Adj Close
        actions=True,  # dividends and splits columns
    )


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Turn a yfinance (or hand-made CSV) table into our standard shape.

    Index: plain dates (no time zone, no time of day), named 'date'.
    Columns: RAW_COLUMNS, as numbers.
    """
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=RAW_COLUMNS, index=pd.DatetimeIndex([], name="date"))
    df = df.copy()
    df.columns = [COLUMN_MAP.get(str(c).strip().lower(), str(c).strip().lower()) for c in df.columns]
    if "date" in df.columns:
        df = df.set_index("date")
    idx = pd.DatetimeIndex(pd.to_datetime(df.index))
    if idx.tz is not None:
        idx = idx.tz_convert(SGT).tz_localize(None)  # Yahoo stamps SGX bars at 00:00 Singapore time
    df.index = idx.normalize()
    df.index.name = "date"
    for col in RAW_COLUMNS:
        if col not in df.columns:
            df[col] = 0.0 if col in ("dividends", "splits") else np.nan
    df = df[RAW_COLUMNS].apply(pd.to_numeric, errors="coerce")
    df["dividends"] = df["dividends"].fillna(0.0)
    df["splits"] = df["splits"].fillna(0.0)
    return df


# --------------------------------------------------------------------------
# Raw cache
# --------------------------------------------------------------------------


def raw_path(settings: Settings, ticker: str) -> Path:
    return settings.path("cache_dir") / f"{ticker}.csv"


def read_raw(path: Path) -> pd.DataFrame | None:
    if not path.exists():
        return None
    df = pd.read_csv(path, index_col="date", parse_dates=["date"])
    return normalize(df)


def _atomic_write(path: Path, write: Callable[[Path], None]) -> None:
    """Write to a temp file, then swap it in, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    write(tmp)
    os.replace(tmp, path)


def write_raw(df: pd.DataFrame, path: Path) -> None:
    _atomic_write(path, lambda p: df.to_csv(p, index_label="date", date_format="%Y-%m-%d"))


def merge(cached: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """Combine cache and fresh download; fresh rows win where dates overlap."""
    if cached is None or cached.empty:
        out = new
    elif new.empty:
        out = cached
    else:
        out = pd.concat([cached[~cached.index.isin(new.index)], new])
    out = out[~out.index.duplicated(keep="last")]
    return out.sort_index()


def history_was_readjusted(cached: pd.DataFrame, new: pd.DataFrame) -> bool:
    """True if Yahoo has rescaled past Adj Close (e.g. after a dividend).

    Compares the adjustment factor (Adj Close / Close) on the overlapping days.
    A dividend changes that factor for every past day. A plain correction to one
    day's price changes Close and Adj Close together, so the factor stays the
    same and the normal merge handles it.
    """
    common = cached.index.intersection(new.index)
    if len(common) == 0:
        return True
    a = cached.loc[common, "adj_close"] / cached.loc[common, "close"]
    b = new.loc[common, "adj_close"] / new.loc[common, "close"]
    both = a.notna() & b.notna()
    if not both.any():
        return False
    rel = ((a[both] - b[both]).abs() / a[both].abs()).max()
    return bool(rel > ADJ_TOLERANCE)


@dataclass
class UpdateResult:
    ticker: str
    mode: str  # "full", "incremental", "imported", "failed"
    rows_total: int = 0
    rows_new: int = 0
    note: str = ""
    error: str = ""

    def __str__(self) -> str:
        if self.mode == "failed":
            return f"{self.ticker}: download FAILED - {self.error}"
        extra = f" ({self.note})" if self.note else ""
        return f"{self.ticker}: {self.mode} update, {self.rows_new} new row(s), {self.rows_total} total{extra}"


def update_ticker(
    ticker: str,
    settings: Settings,
    fetch: Fetcher = yahoo_fetch,
    full: bool = False,
    now=None,
) -> UpdateResult:
    """Download new data for one bank and save it to the raw cache."""
    data_cfg = settings.section("data")
    path = raw_path(settings, ticker)
    cached = None if full else read_raw(path)
    now = to_sgt(now)
    end = pd.Timestamp(now.date()) + pd.Timedelta(days=1)  # end is exclusive, so include today
    # Never store a day whose 5pm close hasn't happened: its prices are still moving.
    latest = latest_completed_session(now, data_cfg.get("exchange_calendar", "XSES"))
    if cached is not None:
        cached = cached[cached.index <= latest]

    def download(start) -> pd.DataFrame:
        got = normalize(fetch(ticker, pd.Timestamp(start), end))
        return got[got.index <= latest]

    try:
        if cached is None or cached.empty:
            new = download(data_cfg["start_date"])
            if new.empty:
                return UpdateResult(ticker, "failed", error="no rows returned")
            write_raw(new, path)
            return UpdateResult(ticker, "full", len(new), len(new))

        overlap = int(data_cfg.get("update_overlap_days", 10))
        start = cached.index[-min(overlap, len(cached))]
        new = download(start)
        if new.empty:
            return UpdateResult(ticker, "failed", len(cached), error="no rows returned; kept cached data")

        if history_was_readjusted(cached, new):
            fresh = download(data_cfg["start_date"])
            if fresh.empty:
                return UpdateResult(ticker, "failed", len(cached), error="full re-download returned no rows")
            write_raw(fresh, path)
            added = len(fresh.index.difference(cached.index))
            return UpdateResult(
                ticker, "full", len(fresh), added, note="adjusted prices changed (likely a dividend) - re-downloaded"
            )

        merged = merge(cached, new)
        write_raw(merged, path)
        added = len(merged.index.difference(cached.index))
        return UpdateResult(ticker, "incremental", len(merged), added)

    except Exception as exc:  # network errors, rate limits, Yahoo changes
        total = 0 if cached is None else len(cached)
        return UpdateResult(ticker, "failed", total, error=f"{type(exc).__name__}: {exc}")


def import_csv(ticker: str, csv_path: Path | str, settings: Settings) -> UpdateResult:
    """Manual fallback if Yahoo stops working: load prices from your own CSV.

    The CSV needs a Date column plus Open/High/Low/Close/Adj Close/Volume
    (Yahoo's download format). Imported rows replace cached rows on the same dates.
    """
    csv_path = Path(csv_path)
    new = normalize(pd.read_csv(csv_path))
    if new.empty:
        return UpdateResult(ticker, "failed", error=f"{csv_path.name} has no rows")
    if new[["close", "adj_close"]].isna().all().all():
        return UpdateResult(ticker, "failed", error=f"{csv_path.name} has no Close or Adj Close column")
    path = raw_path(settings, ticker)
    cached = read_raw(path)
    merged = merge(cached, new)
    write_raw(merged, path)
    added = len(merged) - (0 if cached is None else len(cached))
    return UpdateResult(ticker, "imported", len(merged), added, note=f"from {csv_path.name}")


# --------------------------------------------------------------------------
# Cleaning, choosing the price field, aligning
# --------------------------------------------------------------------------


def clean(df: pd.DataFrame, ticker: str, settings: Settings, now=None) -> tuple[pd.DataFrame, QualityReport]:
    """Fix the harmless problems and report what was fixed."""
    rep = QualityReport()
    cal = settings.section("data").get("exchange_calendar", "XSES")
    df = df.sort_index()

    dups = df.index[df.index.duplicated()].unique()
    if len(dups):
        df = df[~df.index.duplicated(keep="last")]
        rep.add(WARN, ticker, "duplicate_dates", f"removed duplicate dates (kept the latest): {fmt_dates(dups)}")

    blank = df[["open", "high", "low", "close", "adj_close"]].isna().all(axis=1)
    if blank.any():
        rep.add(WARN, ticker, "blank_rows", f"removed rows with no prices: {fmt_dates(df.index[blank])}")
        df = df[~blank]

    if df.empty:
        return df, rep

    # Rows Yahoo sometimes invents on SGX holidays: not a trading day AND no volume
    expected = trading_days(df.index.min(), df.index.max(), cal)
    phantom = ~df.index.isin(expected) & (df["volume"].fillna(0) == 0)
    if phantom.any():
        rep.add(WARN, ticker, "phantom_rows", f"removed zero-volume rows on SGX holidays: {fmt_dates(df.index[phantom])}")
        df = df[~phantom]

    # Today's bar before the 5pm close is still moving - never use it
    latest = latest_completed_session(now, cal)
    unfinished = df.index > latest
    if unfinished.any():
        rep.add(WARN, ticker, "unfinished_day", f"ignored unfinished trading day {fmt_dates(df.index[unfinished])}")
        df = df[~unfinished]

    return df, rep


def choose_price_field(frames: dict[str, pd.DataFrame], settings: Settings) -> tuple[str, QualityReport]:
    """Use Adj Close for all banks if every bank has it complete; otherwise Close for all.

    The same field is used for every bank, so the comparison stays fair.
    """
    rep = QualityReport()
    data_cfg = settings.section("data")
    preferred = FIELD_TO_COLUMN[data_cfg.get("price_field", "Adj Close")]
    fallback = FIELD_TO_COLUMN[data_cfg.get("fallback_price_field", "Close")]
    lacking = [t for t, f in frames.items() if f.empty or f[preferred].isna().any()]
    if not lacking:
        return preferred, rep
    rep.add(
        WARN,
        "ALL",
        "price_field",
        f"{preferred} incomplete for {', '.join(lacking)} - using {fallback} for every bank "
        "(dividends are NOT included in returns)",
    )
    return fallback, rep


def align(frames: dict[str, pd.DataFrame]) -> pd.DatetimeIndex:
    """Dates on which every bank has data."""
    common = None
    for f in frames.values():
        common = f.index if common is None else common.intersection(f.index)
    return common.sort_values()


# --------------------------------------------------------------------------
# Processed outputs
# --------------------------------------------------------------------------


@dataclass
class PipelineResult:
    updates: list[UpdateResult] = field(default_factory=list)
    report: QualityReport = field(default_factory=QualityReport)
    price_field: str = ""
    first_date: str = ""
    last_date: str = ""
    rows: int = 0
    written: bool = False

    @property
    def ok(self) -> bool:
        return self.report.ok and self.written


def build_processed(
    frames: dict[str, pd.DataFrame], price_field: str
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    dates = align(frames)
    prices = pd.DataFrame({t: f.loc[dates, price_field] for t, f in frames.items()})
    prices.index.name = "date"
    # Daily simple return: R_t = P_t / P_(t-1) - 1. The first day has no return, so it is dropped.
    returns = prices.pct_change().iloc[1:]
    ohlcv = pd.concat(
        [f.loc[dates].assign(ticker=t) for t, f in frames.items()]
    ).reset_index().set_index(["date", "ticker"]).sort_index()
    return prices, returns, ohlcv


def save_processed(settings: Settings, prices, returns, ohlcv, meta: dict) -> None:
    out = settings.path("processed_dir")
    _atomic_write(out / "prices.parquet", lambda p: prices.to_parquet(p))
    _atomic_write(out / "returns.parquet", lambda p: returns.to_parquet(p))
    _atomic_write(out / "ohlcv.parquet", lambda p: ohlcv.to_parquet(p))
    _atomic_write(out / "prices.csv", lambda p: prices.to_csv(p, date_format="%Y-%m-%d"))
    _atomic_write(out / "returns.csv", lambda p: returns.to_csv(p, date_format="%Y-%m-%d"))
    _atomic_write(out / "metadata.json", lambda p: p.write_text(json.dumps(meta, indent=2), encoding="utf-8"))


def load_processed(settings: Settings) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """For later milestones: read prices, returns and metadata."""
    out = settings.path("processed_dir")
    prices = pd.read_parquet(out / "prices.parquet")
    returns = pd.read_parquet(out / "returns.parquet")
    meta = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
    return prices, returns, meta


def process_cache(
    settings: Settings, now=None, result: PipelineResult | None = None, write: bool = True
) -> PipelineResult:
    """Clean, validate, align and store whatever is in the raw cache (no downloading).

    write=False only checks the data (used by the notebooks) and saves nothing.
    """
    result = result or PipelineResult()
    frames: dict[str, pd.DataFrame] = {}
    for stock in settings.universe:
        raw = read_raw(raw_path(settings, stock.ticker))
        if raw is None or raw.empty:
            result.report.add("ERROR", stock.ticker, "no_cache", "no cached data - run 'update' first")
            frames[stock.ticker] = pd.DataFrame(columns=RAW_COLUMNS)
            continue
        cleaned, rep = clean(raw, stock.ticker, settings, now)
        result.report.extend(rep)
        frames[stock.ticker] = cleaned

    if not result.report.ok:
        return result

    price_field, rep = choose_price_field(frames, settings)
    result.report.extend(rep)
    result.price_field = price_field
    min_rows = int(settings.section("metrics")["long_window"]) + 1
    result.report.extend(validate(frames, settings.section("data"), price_field, min_rows, now))
    if not result.report.ok:
        return result  # fail safely: keep the previous processed files

    prices, returns, ohlcv = build_processed(frames, price_field)
    result.first_date = f"{prices.index.min():%Y-%m-%d}"
    result.last_date = f"{prices.index.max():%Y-%m-%d}"
    result.rows = len(prices)
    meta = {
        "built_at_sgt": to_sgt(now).strftime("%Y-%m-%d %H:%M:%S"),
        "data_as_of": result.last_date,
        "first_date": result.first_date,
        "rows": result.rows,
        "price_field": price_field,
        "tickers": settings.tickers,
        "warnings": [str(i) for i in result.report.warnings],
        "downloads": [str(u) for u in result.updates],
    }
    if not write:
        return result
    save_processed(settings, prices, returns, ohlcv, meta)
    result.written = True
    return result


def run_update(settings: Settings, fetch: Fetcher = yahoo_fetch, full: bool = False, now=None) -> PipelineResult:
    """The daily job: download -> cache -> clean -> validate -> align -> store."""
    result = PipelineResult()
    for stock in settings.universe:
        u = update_ticker(stock.ticker, settings, fetch, full=full, now=now)
        result.updates.append(u)
        if u.mode == "failed":
            level = "WARN" if u.rows_total else "ERROR"
            result.report.add(level, stock.ticker, "download", f"download failed ({u.error})")
    return process_cache(settings, now, result)
