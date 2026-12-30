"""Rankings, the research signal, and the daily gauge values.

Ranking: the bank with the highest relative-strength score is Strong, the
lowest is Weak, the one in between is Neutral.

Signal: lean towards the Strong bank and away from the Weak one. This is the
same rule the backtest tests (45% / 30% / 25%), so the daily
message and the backtest always describe the same thing.

Confidence is deliberately modest. Until the backtest shows an edge out of
sample, it never goes above Medium:

    Medium - correlation regime is Normal on BOTH the 20-day and 60-day windows,
             AND the ranking has held for at least `stable_days` trading days
    Low    - everything else (banks moving in lockstep, diverging, regime
             shifting between windows, or a ranking that just changed)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import pandas as pd

from straits_gauge import regime as rg
from straits_gauge.config import Settings
from straits_gauge.indicators import Indicators

STRONG, NEUTRAL, WEAK = "Strong", "Neutral", "Weak"


def rank_labels(rs_row: pd.Series) -> dict[str, str] | None:
    """{'D05.SI': 'Strong', ...} for one day, or None if any score is blank."""
    if rs_row.isna().any() or len(rs_row) < 2:
        return None
    order = rs_row.sort_values(ascending=False, kind="mergesort").index  # stable on ties
    labels = {t: NEUTRAL for t in rs_row.index}
    labels[order[0]] = STRONG
    labels[order[-1]] = WEAK
    return labels


def label_history(rs: pd.DataFrame) -> pd.Series:
    """One ranking per day, as a short text key like 'D05.SI>O39.SI>U11.SI' (blank if not ready)."""

    def key(row):
        if row.isna().any():
            return None
        return ">".join(row.sort_values(ascending=False, kind="mergesort").index)

    return rs.apply(key, axis=1)


def stable_days(history: pd.Series, date) -> int:
    """How many trading days in a row (ending on `date`) the ranking has been the same."""
    upto = history.loc[:date]
    today = upto.iloc[-1]
    if today is None:
        return 0
    count = 0
    for value in reversed(upto.tolist()):
        if value != today:
            break
        count += 1
    return count


@dataclass
class Signal:
    text: str
    confidence: str  # "Low" or "Medium"; "None" if there isn't enough data
    reasons: list[str] = field(default_factory=list)


def make_signal(
    labels: dict[str, str] | None,
    names: dict[str, str],
    regime_short: str | None,
    regime_long: str | None,
    days_stable: int,
    min_stable: int,
) -> Signal:
    if labels is None or regime_short is None:
        return Signal("No signal - not enough history yet", "None", ["rolling windows not full"])
    strong = names[next(t for t, v in labels.items() if v == STRONG)]
    weak = names[next(t for t, v in labels.items() if v == WEAK)]

    reasons = []
    if regime_short == rg.HIGH:
        reasons.append("banks moving together (high correlation)")
    elif regime_short == rg.LOW:
        reasons.append("banks diverging (low correlation)")
    if regime_long is not None and regime_long != regime_short:
        reasons.append("short- and long-window regimes disagree")
    if days_stable < min_stable:
        reasons.append(f"ranking held only {days_stable} day(s)")

    medium = regime_short == rg.NORMAL and regime_long == rg.NORMAL and days_stable >= min_stable
    if medium:
        reasons.append(f"normal regime and ranking held {days_stable} days")
        return Signal(f"Moderate {strong} overweight / {weak} underweight", "Medium", reasons)
    return Signal(f"Mild {strong} overweight / {weak} underweight", "Low", reasons)


@dataclass
class BankGauge:
    ticker: str
    name: str
    returns: dict[int, float]  # {5: 0.012, 20: 0.031, 60: -0.004}
    volatility: float
    rs: float
    label: str | None
    beta: float


@dataclass
class Gauge:
    date: str
    banks: list[BankGauge]
    corr_short: dict[str, float]  # "DBS-OCBC": 0.81, ...
    avg_corr_short: float
    avg_corr_long: float
    regime: str | None
    regime_long: str | None
    regime_note: str
    previous_regime: str | None
    regime_changed: bool
    previous_labels: dict[str, str] | None
    ranking_changed: bool
    days_stable: int
    signal: Signal
    short_window: int
    long_window: int
    price_field: str = ""
    data_warnings: list[str] = field(default_factory=list)
    compared_with: str = ""  # date the "changed" fields compare against
    days_skipped: bool = False  # True when that date is earlier than the previous trading day

    def to_dict(self) -> dict:
        return asdict(self)


def _f(x) -> float:
    return float(x) if pd.notna(x) else float("nan")


def build_gauge(ind: Indicators, settings: Settings, date=None, meta: dict | None = None, since=None) -> Gauge:
    """All the numbers for one day's report. Defaults to the latest day.

    Changes are measured against the previous trading day, or against `since`
    (the data date of the last report sent) when days were missed in between.
    """
    meta = meta or {}
    dates = ind.prices.index
    date = dates[-1] if date is None else pd.Timestamp(date)
    if date not in dates:
        earlier = dates[dates <= date]
        if not len(earlier):
            raise ValueError(f"no data on or before {date:%Y-%m-%d}")
        date = earlier[-1]  # e.g. a weekend -> the Friday before
    pos = dates.get_loc(date)
    prev = day_before = dates[pos - 1] if pos > 0 else None
    if since is not None and prev is not None:
        earlier = dates[dates <= min(pd.Timestamp(since), prev)]
        if len(earlier):
            prev = earlier[-1]

    names = {s.ticker: s.short_name for s in settings.universe}
    rcfg = settings.section("regime")
    min_stable = int(settings.raw.get("signal", {}).get("stable_days_for_medium", 5))

    labels = rank_labels(ind.rs.loc[date])
    prev_labels = rank_labels(ind.rs.loc[prev]) if prev is not None else None
    hist = label_history(ind.rs)
    days = stable_days(hist, date)

    hi, lo = float(rcfg["high_correlation_threshold"]), float(rcfg["normal_correlation_threshold"])
    avg_s = _f(ind.corr_short.loc[date, "average"])
    avg_l = _f(ind.corr_long.loc[date, "average"])
    reg_s = rg.classify(avg_s, hi, lo)
    reg_l = rg.classify(avg_l, hi, lo)
    prev_reg = rg.classify(_f(ind.corr_short.loc[prev, "average"]), hi, lo) if prev is not None else None

    banks = [
        BankGauge(
            ticker=t,
            name=names.get(t, t),
            returns={h: _f(df.loc[date, t]) for h, df in ind.cumulative.items()},
            volatility=_f(ind.volatility.loc[date, t]),
            rs=_f(ind.rs.loc[date, t]),
            label=labels[t] if labels else None,
            beta=_f(ind.beta.loc[date, t]),
        )
        for t in ind.tickers
    ]
    corr_pairs = {}
    for col in ind.corr_short.columns:
        if col == "average":
            continue
        a, b = col.split("|")
        corr_pairs[f"{names.get(a, a)}-{names.get(b, b)}"] = _f(ind.corr_short.loc[date, col])

    return Gauge(
        date=f"{date:%Y-%m-%d}",
        banks=banks,
        corr_short=corr_pairs,
        avg_corr_short=avg_s,
        avg_corr_long=avg_l,
        regime=reg_s,
        regime_long=reg_l,
        regime_note=rg.INTERPRETATION.get(reg_s, ""),
        previous_regime=prev_reg,
        regime_changed=prev_reg is not None and reg_s is not None and prev_reg != reg_s,
        previous_labels=prev_labels,
        ranking_changed=prev_labels is not None and labels is not None and prev_labels != labels,
        days_stable=days,
        signal=make_signal(labels, names, reg_s, reg_l, days, min_stable),
        short_window=ind.short_window,
        long_window=ind.long_window,
        price_field=meta.get("price_field", ""),
        data_warnings=list(meta.get("warnings", [])),
        compared_with=f"{prev:%Y-%m-%d}" if prev is not None else "",
        days_skipped=prev is not None and prev < day_before,
    )
