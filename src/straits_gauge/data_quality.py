"""Data-quality checks that run before any calculation.

Two levels of problem:

* ERROR - the data cannot be trusted. Nothing downstream runs and the previous
  processed files are left untouched ("fail safely").
* WARN  - something looks off. Calculations still run, but the issue is
  reported (and sent as a Telegram data alert).

The SGX trading calendar (exchange code XSES) tells us which days the market
was open, so a public holiday is never mistaken for missing data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import pandas as pd

ERROR = "ERROR"
WARN = "WARN"

SGT = "Asia/Singapore"
PRICE_COLUMNS = ["open", "high", "low", "close", "adj_close"]


@dataclass(frozen=True)
class Issue:
    level: str  # ERROR or WARN
    ticker: str  # a ticker, or "ALL" for problems across the three banks
    check: str  # short machine-friendly name, e.g. "stale"
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.ticker}: {self.message}"


@dataclass
class QualityReport:
    issues: list[Issue] = field(default_factory=list)

    def add(self, level: str, ticker: str, check: str, message: str) -> None:
        self.issues.append(Issue(level, ticker, check, message))

    def extend(self, other: "QualityReport") -> None:
        self.issues.extend(other.issues)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == ERROR]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == WARN]

    @property
    def ok(self) -> bool:
        """True when there are no errors (warnings are allowed)."""
        return not self.errors


def fmt_dates(dates, limit: int = 5) -> str:
    """'2024-01-02, 2024-01-03 (+4 more)' - keeps messages short."""
    dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in dates]
    shown = ", ".join(dates[:limit])
    return shown + (f" (+{len(dates) - limit} more)" if len(dates) > limit else "")


# --------------------------------------------------------------------------
# SGX calendar
# --------------------------------------------------------------------------


# Official SGX closures the calendar package doesn't have yet (it stops at 2026).
# Weekday public holidays, including Mondays in lieu of a Sunday holiday, from
# https://www.mom.gov.sg/employment-practices/public-holidays
EXTRA_HOLIDAYS = {
    "XSES": pd.DatetimeIndex(
        [
            "2027-01-01",  # New Year's Day
            "2027-02-08",  # Chinese New Year (Monday in lieu)
            "2027-03-10",  # Hari Raya Puasa
            "2027-03-26",  # Good Friday
            "2027-05-17",  # Hari Raya Haji
            "2027-05-20",  # Vesak Day
            "2027-08-09",  # National Day
            "2027-10-28",  # Deepavali
        ]
    )
}


@lru_cache(maxsize=4)
def _calendar(name: str):
    import pandas_market_calendars as mcal

    return mcal.get_calendar(name)


@lru_cache(maxsize=64)
def _trading_days_cached(start: str, end: str, calendar: str) -> pd.DatetimeIndex:
    days = _calendar(calendar).valid_days(start, end)
    days = pd.DatetimeIndex(days.tz_localize(None).normalize())
    return days[~days.isin(EXTRA_HOLIDAYS.get(calendar, []))]


def trading_days(start, end, calendar: str = "XSES") -> pd.DatetimeIndex:
    """All SGX trading dates from start to end, inclusive (time-zone-free dates)."""
    s = pd.Timestamp(start).strftime("%Y-%m-%d")
    e = pd.Timestamp(end).strftime("%Y-%m-%d")
    return _trading_days_cached(s, e, calendar)


def holidays_known(year: int, calendar: str = "XSES") -> bool:
    """False if the calendar lists no holidays at all for that year (so it isn't filled in yet)."""
    first, last = f"{year}-01-01", f"{year}-12-31"
    return len(trading_days(first, last, calendar)) < len(pd.bdate_range(first, last))


def to_sgt(now=None) -> pd.Timestamp:
    """The current time (or the given time) in Singapore time."""
    if now is None:
        return pd.Timestamp.now(tz=SGT)
    now = pd.Timestamp(now)
    return now.tz_localize(SGT) if now.tzinfo is None else now.tz_convert(SGT)


def latest_completed_session(now=None, calendar: str = "XSES") -> pd.Timestamp:
    """The most recent SGX trading day whose 5pm close has already happened."""
    now = to_sgt(now)
    schedule = _calendar(calendar).schedule(now - pd.Timedelta(days=30), now + pd.Timedelta(days=1))
    schedule = schedule[~schedule.index.isin(EXTRA_HOLIDAYS.get(calendar, []))]
    closed = schedule[schedule["market_close"] <= now]
    return pd.Timestamp(closed.index[-1]).normalize()


# --------------------------------------------------------------------------
# Checks on one bank
# --------------------------------------------------------------------------


def check_ticker(
    df: pd.DataFrame,
    ticker: str,
    data_cfg: dict,
    price_field: str,
    min_rows: int,
    now=None,
) -> QualityReport:
    """Run every single-bank check. `df` is the cleaned frame for one ticker."""
    rep = QualityReport()
    cal = data_cfg.get("exchange_calendar", "XSES")

    if df is None or df.empty:
        rep.add(ERROR, ticker, "empty", "no price data at all")
        return rep

    # Dates
    if df.index.has_duplicates:
        dups = df.index[df.index.duplicated()].unique()
        rep.add(ERROR, ticker, "duplicate_dates", f"duplicate dates: {fmt_dates(dups)}")
    if not df.index.is_monotonic_increasing:
        rep.add(ERROR, ticker, "unsorted", "dates are not in ascending order")

    # The price we calculate with must be complete and positive
    if price_field not in df.columns:
        rep.add(ERROR, ticker, "price_field", f"column '{price_field}' is missing")
        return rep
    px = df[price_field]
    if px.isna().any():
        rep.add(ERROR, ticker, "missing_price", f"blank {price_field} on {fmt_dates(df.index[px.isna()])}")
    if (px <= 0).any():
        rep.add(ERROR, ticker, "non_positive_price", f"zero/negative {price_field} on {fmt_dates(df.index[px <= 0])}")

    # Other prices: report, but they don't block (analytics use the close)
    for col in [c for c in PRICE_COLUMNS if c in df.columns and c != price_field]:
        bad = df[col] <= 0
        if bad.any():
            rep.add(WARN, ticker, "non_positive_price", f"zero/negative {col} on {fmt_dates(df.index[bad])}")

    if {"open", "high", "low", "close"}.issubset(df.columns):
        o, h, lo, c = df["open"], df["high"], df["low"], df["close"]
        eps = 1e-9
        impossible = (h < lo - eps) | (h < o - eps) | (h < c - eps) | (lo > o + eps) | (lo > c + eps)
        impossible &= df[["open", "high", "low", "close"]].notna().all(axis=1)
        if impossible.any():
            rep.add(
                WARN,
                ticker,
                "high_low",
                f"impossible high/low (high below low, open or close) on {fmt_dates(df.index[impossible])}",
            )

    if "volume" in df.columns:
        if (df["volume"] < 0).any():
            rep.add(WARN, ticker, "volume", f"negative volume on {fmt_dates(df.index[df['volume'] < 0])}")
        zero = df["volume"] == 0
        if zero.any():
            rep.add(WARN, ticker, "zero_volume", f"zero volume on {zero.sum()} day(s): {fmt_dates(df.index[zero])}")

    # Suspiciously big one-day moves (often a data error, sometimes real news)
    max_move = float(data_cfg.get("max_daily_move", 0.15))
    moves = px.pct_change().abs()
    big = moves > max_move
    if big.any():
        rep.add(
            WARN,
            ticker,
            "extreme_move",
            f"one-day move above {max_move:.0%} on {fmt_dates(df.index[big])} - check for a data error",
        )

    # Missing trading days, judged against the SGX calendar
    first, last = df.index.min(), df.index.max()
    expected = trading_days(first, last, cal)
    missing = expected.difference(df.index)
    if len(missing):
        rep.add(WARN, ticker, "missing_days", f"{len(missing)} SGX trading day(s) missing: {fmt_dates(missing)}")
    extra = df.index.difference(expected)
    if len(extra):
        rep.add(
            WARN,
            ticker,
            "non_trading_days",
            f"rows on days the SGX calendar says were holidays: {fmt_dates(extra)}",
        )

    # Enough history?
    if len(df) < min_rows:
        rep.add(ERROR, ticker, "too_short", f"only {len(df)} rows; at least {min_rows} are needed")
    years = (last - first).days / 365.25
    min_years = float(data_cfg.get("min_history_years", 3))
    if years < min_years:
        rep.add(WARN, ticker, "short_history", f"{years:.1f} years of history; the target is at least {min_years:g}")

    # Is the data up to date?
    rep.extend(check_freshness(last, ticker, data_cfg, now))
    return rep


def check_freshness(last_date, ticker: str, data_cfg: dict, now=None) -> QualityReport:
    rep = QualityReport()
    cal = data_cfg.get("exchange_calendar", "XSES")
    latest = latest_completed_session(now, cal)
    last_date = pd.Timestamp(last_date).normalize()
    if last_date >= latest:
        return rep
    behind = len(trading_days(last_date + pd.Timedelta(days=1), latest, cal))
    limit = int(data_cfg.get("stale_after_trading_days", 3))
    when = f"latest data is {last_date:%Y-%m-%d}; last SGX close was {latest:%Y-%m-%d}"
    if behind > limit:
        rep.add(WARN, ticker, "stale", f"STALE - {behind} trading days behind ({when})")
    elif behind > 0:
        rep.add(WARN, ticker, "not_current", f"{behind} trading day(s) behind ({when}); Yahoo can lag")
    return rep


# --------------------------------------------------------------------------
# Checks across the three banks
# --------------------------------------------------------------------------


def check_alignment(frames: dict[str, pd.DataFrame]) -> QualityReport:
    """Every bank should have exactly the same trading dates."""
    rep = QualityReport()
    frames = {t: f for t, f in frames.items() if f is not None and not f.empty}
    if len(frames) < 2:
        return rep
    union = None
    for f in frames.values():
        union = f.index if union is None else union.union(f.index)
    for t, f in frames.items():
        gaps = union.difference(f.index)
        if len(gaps):
            rep.add(
                WARN,
                t,
                "unaligned",
                f"missing {len(gaps)} date(s) the other banks have (those dates are dropped): {fmt_dates(gaps)}",
            )
    return rep


def validate(
    frames: dict[str, pd.DataFrame],
    data_cfg: dict,
    price_field: str,
    min_rows: int,
    now=None,
) -> QualityReport:
    rep = QualityReport()
    for ticker, df in frames.items():
        rep.extend(check_ticker(df, ticker, data_cfg, price_field, min_rows, now))
    rep.extend(check_alignment(frames))
    return rep
