import json

import numpy as np
import pandas as pd
import pytest

from conftest import NOW
from straits_gauge.data_loader import (
    import_csv,
    load_processed,
    normalize,
    raw_path,
    read_raw,
    run_update,
)


def checks(result):
    return {(i.level, i.ticker, i.check) for i in result.report.issues}


def test_normalize_strips_timezone_and_renames(market):
    df = normalize(market["D05.SI"])
    assert df.index.tz is None
    assert df.index[0] == pd.Timestamp("2021-01-04")  # first SGX trading day of 2021
    assert list(df.columns) == ["open", "high", "low", "close", "adj_close", "volume", "dividends", "splits"]


def test_first_run_downloads_full_history(settings, yahoo):
    res = run_update(settings, yahoo, now=NOW)
    assert res.ok, res.report.issues
    assert [u.mode for u in res.updates] == ["full"] * 3
    assert all(start == pd.Timestamp("2021-01-01") for _, start, _ in yahoo.calls)
    for t in settings.tickers:
        assert raw_path(settings, t).exists()

    prices, returns, meta = load_processed(settings)
    assert list(prices.columns) == settings.tickers
    assert meta["data_as_of"] == "2026-11-27"
    assert meta["price_field"] == "adj_close"
    assert len(returns) == len(prices) - 1
    # R_t = P_t / P_(t-1) - 1
    expected = prices["D05.SI"].iloc[1] / prices["D05.SI"].iloc[0] - 1
    assert returns["D05.SI"].iloc[0] == pytest.approx(expected)
    assert (settings.path("processed_dir") / "prices.csv").exists()


def test_second_run_is_incremental(settings, market, yahoo):
    # First run on data that stops a week early
    cut = {t: df[df.index.tz_localize(None) <= "2026-11-20"] for t, df in market.items()}
    yahoo.market = cut
    run_update(settings, yahoo, now=NOW)

    # Next run: the full market is available
    yahoo.market = market
    yahoo.calls.clear()
    res = run_update(settings, yahoo, now=NOW)
    assert res.ok
    assert [u.mode for u in res.updates] == ["incremental"] * 3
    assert all(u.rows_new == 5 for u in res.updates)  # 23-27 Nov
    # Only the last ~10 trading days were re-downloaded, not 2021 onwards
    assert all(start > pd.Timestamp("2026-11-01") for _, start, _ in yahoo.calls)
    assert read_raw(raw_path(settings, "D05.SI")).index.max() == pd.Timestamp("2026-11-27")


def test_dividend_readjustment_triggers_full_redownload(settings, market, yahoo):
    run_update(settings, yahoo, now=NOW)
    # Yahoo rescales every past Adj Close (as it does after an ex-dividend date)
    readjusted = {t: df.copy() for t, df in market.items()}
    readjusted["O39.SI"]["Adj Close"] *= 0.97
    yahoo.market = readjusted
    yahoo.calls.clear()
    res = run_update(settings, yahoo, now=NOW)
    modes = {u.ticker: u.mode for u in res.updates}
    assert modes == {"D05.SI": "incremental", "O39.SI": "full", "U11.SI": "incremental"}
    cached = read_raw(raw_path(settings, "O39.SI"))
    assert cached["adj_close"].iloc[0] == pytest.approx(readjusted["O39.SI"]["Adj Close"].iloc[0])


def test_failed_download_keeps_cache_and_warns(settings, yahoo):
    run_update(settings, yahoo, now=NOW)
    yahoo.fail.add("U11.SI")
    res = run_update(settings, yahoo, now=NOW)
    assert res.ok  # still usable, from the cache
    assert ("WARN", "U11.SI", "download") in checks(res)


def test_failed_first_download_stops_safely(settings, yahoo):
    yahoo.fail.add("U11.SI")
    res = run_update(settings, yahoo, now=NOW)
    assert not res.ok and not res.written
    assert ("ERROR", "U11.SI", "download") in checks(res)
    assert not (settings.path("processed_dir") / "prices.parquet").exists()


def test_errors_leave_previous_processed_files_untouched(settings, market, yahoo):
    run_update(settings, yahoo, now=NOW)
    before = (settings.path("processed_dir") / "metadata.json").read_text()
    bad = {t: df.copy() for t, df in market.items()}
    bad["D05.SI"].iloc[-1, bad["D05.SI"].columns.get_loc("Adj Close")] = -5.0
    bad["D05.SI"].iloc[-1, bad["D05.SI"].columns.get_loc("Close")] = -5.0
    yahoo.market = bad
    res = run_update(settings, yahoo, now=NOW)
    assert not res.ok
    assert ("ERROR", "D05.SI", "non_positive_price") in checks(res)
    assert (settings.path("processed_dir") / "metadata.json").read_text() == before


def test_unfinished_day_is_ignored(settings, market, yahoo):
    # Monday 30 Nov at 2pm: Yahoo already shows a partial Monday bar
    monday = pd.Timestamp("2026-11-30", tz="Asia/Singapore")
    extra = {t: pd.concat([df, df.iloc[[-1]].set_axis([monday])]) for t, df in market.items()}
    yahoo.market = extra
    res = run_update(settings, yahoo, now="2026-11-30 14:00")
    assert res.ok and res.last_date == "2026-11-27"
    # The half-day bar is dropped before it reaches the cache, so there's nothing to warn about
    assert read_raw(raw_path(settings, "D05.SI")).index.max() == pd.Timestamp("2026-11-27")


def test_phantom_holiday_row_is_removed(settings, market, yahoo):
    xmas = pd.Timestamp("2025-12-25", tz="Asia/Singapore")
    fake = {t: df.copy() for t, df in market.items()}
    row = fake["D05.SI"].loc["2025-12-24"].copy()
    row["Volume"] = 0.0
    fake["D05.SI"].loc[xmas] = row
    fake["D05.SI"] = fake["D05.SI"].sort_index()
    yahoo.market = fake
    res = run_update(settings, yahoo, now=NOW)
    assert res.ok
    assert ("WARN", "D05.SI", "phantom_rows") in checks(res)
    prices, _, _ = load_processed(settings)
    assert pd.Timestamp("2025-12-25") not in prices.index


def test_falls_back_to_close_when_adj_close_missing(settings, market, yahoo):
    fake = {t: df.copy() for t, df in market.items()}
    fake["O39.SI"] = fake["O39.SI"].drop(columns=["Adj Close"])
    yahoo.market = fake
    res = run_update(settings, yahoo, now=NOW)
    assert res.ok and res.price_field == "close"
    assert ("WARN", "ALL", "price_field") in checks(res)


def test_dates_are_aligned_across_banks(settings, market, yahoo):
    fake = {t: df.copy() for t, df in market.items()}
    fake["U11.SI"] = fake["U11.SI"].drop(pd.Timestamp("2024-05-02", tz="Asia/Singapore"))
    yahoo.market = fake
    res = run_update(settings, yahoo, now=NOW)
    assert res.ok
    prices, _, _ = load_processed(settings)
    assert pd.Timestamp("2024-05-02") not in prices.index
    assert not prices.isna().any().any()


def test_import_csv_fallback(settings, market, yahoo, tmp_path):
    run_update(settings, yahoo, now=NOW)
    # A Yahoo-style CSV with a corrected close for one day
    csv = tmp_path / "dbs.csv"
    df = market["D05.SI"].tail(3).copy()
    df.index = df.index.tz_localize(None).strftime("%Y-%m-%d")
    df.index.name = "Date"
    df["Close"] = df["Adj Close"] = 50.0
    df.to_csv(csv)
    res = import_csv("D05.SI", csv, settings)
    assert res.mode == "imported"
    assert read_raw(raw_path(settings, "D05.SI"))["close"].iloc[-1] == 50.0


def test_unfinished_day_is_never_cached_and_no_false_readjust(settings, market, yahoo):
    """Monday 10:30am: Yahoo shows a half-day bar. It must not be stored, and a
    later run with a different half-day price must NOT trigger a full re-download."""
    monday = pd.Timestamp("2026-11-30", tz="Asia/Singapore")

    def with_monday(scale):
        out = {}
        for t, df in market.items():
            bar = df.iloc[[-1]].set_axis([monday]).copy()
            bar[["Open", "High", "Low", "Close", "Adj Close"]] *= scale
            out[t] = pd.concat([df, bar])
        return out

    yahoo.market = with_monday(1.01)
    run_update(settings, yahoo, now="2026-11-30 10:30")
    assert read_raw(raw_path(settings, "D05.SI")).index.max() == pd.Timestamp("2026-11-27")

    yahoo.market = with_monday(1.02)
    res = run_update(settings, yahoo, now="2026-11-30 11:30")
    assert [u.mode for u in res.updates] == ["incremental"] * 3


def test_single_day_price_correction_is_not_a_readjustment(settings, market, yahoo):
    run_update(settings, yahoo, now=NOW)
    fixed = {t: df.copy() for t, df in market.items()}
    fixed["D05.SI"].iloc[-1, fixed["D05.SI"].columns.get_loc("Close")] *= 1.002
    fixed["D05.SI"].iloc[-1, fixed["D05.SI"].columns.get_loc("Adj Close")] *= 1.002
    yahoo.market = fixed
    res = run_update(settings, yahoo, now=NOW)
    assert res.updates[0].mode == "incremental"
    assert read_raw(raw_path(settings, "D05.SI"))["close"].iloc[-1] == pytest.approx(
        fixed["D05.SI"]["Close"].iloc[-1]
    )


def test_check_only_mode_saves_nothing(settings, yahoo):
    from straits_gauge.data_loader import process_cache, update_ticker

    for t in settings.tickers:
        update_ticker(t, settings, yahoo, now=NOW)
    res = process_cache(settings, now=NOW, write=False)
    assert res.report.ok and not res.written
    assert not (settings.path("processed_dir") / "prices.parquet").exists()
