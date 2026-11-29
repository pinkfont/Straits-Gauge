import pandas as pd

from conftest import NOW, make_market
from straits_gauge.data_loader import normalize
from straits_gauge.data_quality import (
    check_alignment,
    check_freshness,
    check_ticker,
    latest_completed_session,
    trading_days,
)

DATA_CFG = {
    "exchange_calendar": "XSES",
    "stale_after_trading_days": 3,
    "min_history_years": 3,
    "max_daily_move": 0.15,
}


def clean_frame(ticker="D05.SI"):
    return normalize(make_market()[ticker])


def checks(rep):
    return {(i.level, i.check) for i in rep.issues}


def run(df, now=NOW):
    return check_ticker(df, "D05.SI", DATA_CFG, "adj_close", 61, now)


# ---- calendar -------------------------------------------------------------


def test_sgx_holidays_are_not_trading_days():
    days = trading_days("2025-12-22", "2026-01-05")
    assert pd.Timestamp("2025-12-25") not in days  # Christmas
    assert pd.Timestamp("2026-01-01") not in days  # New Year
    assert pd.Timestamp("2025-12-24") in days


def test_latest_completed_session():
    # Friday 27 Nov 2026, before and after the 5pm close
    assert latest_completed_session("2026-11-27 16:00") == pd.Timestamp("2026-11-26")
    assert latest_completed_session("2026-11-27 17:30") == pd.Timestamp("2026-11-27")
    # Weekend -> Friday
    assert latest_completed_session("2026-11-29 12:00") == pd.Timestamp("2026-11-27")


# ---- clean data -----------------------------------------------------------


def test_clean_data_has_no_issues():
    rep = run(clean_frame())
    assert rep.ok
    assert rep.issues == []


# ---- errors (block calculations) -----------------------------------------


def test_negative_price_is_an_error():
    df = clean_frame()
    df.iloc[100, df.columns.get_loc("adj_close")] = -1.0
    rep = run(df)
    assert not rep.ok and ("ERROR", "non_positive_price") in checks(rep)


def test_blank_price_is_an_error():
    df = clean_frame()
    df.iloc[50, df.columns.get_loc("adj_close")] = float("nan")
    assert ("ERROR", "missing_price") in checks(run(df))


def test_duplicate_dates_are_an_error():
    df = clean_frame()
    df = pd.concat([df, df.iloc[[10]]])
    rep = run(df)
    assert ("ERROR", "duplicate_dates") in checks(rep)
    assert ("ERROR", "unsorted") in checks(rep)


def test_too_little_data_is_an_error():
    df = clean_frame().iloc[-30:]
    assert ("ERROR", "too_short") in checks(run(df))


def test_empty_is_an_error():
    assert not run(clean_frame().iloc[0:0]).ok


# ---- warnings (reported, calculations still run) -------------------------


def test_missing_trading_day_is_a_warning():
    df = clean_frame().drop(pd.Timestamp("2024-03-05"))
    rep = run(df)
    assert rep.ok
    msg = [i.message for i in rep.issues if i.check == "missing_days"][0]
    assert "2024-03-05" in msg


def test_impossible_high_low_is_a_warning():
    df = clean_frame()
    df.iloc[200, df.columns.get_loc("high")] = df["low"].iloc[200] * 0.5
    rep = run(df)
    assert rep.ok and ("WARN", "high_low") in checks(rep)


def test_extreme_move_is_a_warning():
    df = clean_frame()
    df.iloc[300, df.columns.get_loc("adj_close")] *= 1.5
    assert ("WARN", "extreme_move") in checks(run(df))


def test_zero_volume_is_a_warning():
    df = clean_frame()
    df.iloc[5, df.columns.get_loc("volume")] = 0
    assert ("WARN", "zero_volume") in checks(run(df))


def test_short_history_is_a_warning():
    df = clean_frame().loc["2025-01-01":]
    rep = run(df)
    assert rep.ok and ("WARN", "short_history") in checks(rep)


# ---- freshness -------------------------------------------------------------


def test_one_day_behind_is_not_current():
    rep = check_freshness("2026-11-26", "D05.SI", DATA_CFG, NOW)
    assert checks(rep) == {("WARN", "not_current")}


def test_more_than_three_days_behind_is_stale():
    rep = check_freshness("2026-11-20", "D05.SI", DATA_CFG, NOW)
    assert checks(rep) == {("WARN", "stale")}
    assert "5 trading days behind" in rep.issues[0].message


def test_up_to_date_is_fine():
    assert check_freshness("2026-11-27", "D05.SI", DATA_CFG, NOW).issues == []


# ---- alignment -------------------------------------------------------------


def test_unaligned_dates_are_reported():
    frames = {t: normalize(df) for t, df in make_market().items()}
    frames["U11.SI"] = frames["U11.SI"].drop(pd.Timestamp("2023-06-01"))
    rep = check_alignment(frames)
    assert [(i.ticker, i.check) for i in rep.issues] == [("U11.SI", "unaligned")]
