"""Milestone 3 rolling metrics for the three banks.

Every number here is TRAILING: the value on day t uses only prices up to and
including day t. Nothing looks at future data, and nothing uses full-sample
averages or standard deviations. A window that isn't full yet gives a blank
(NaN) rather than a guess.

Inputs are the processed files from Milestone 2:
    prices  - one column per bank, daily adjusted close
    returns - one column per bank, daily simple return R_t = P_t / P_(t-1) - 1
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pandas as pd

from straits_gauge.config import Settings


def cumulative_return(prices: pd.DataFrame, days: int) -> pd.DataFrame:
    """Return over the last `days` trading days: P_t / P_(t-days) - 1."""
    return prices / prices.shift(days) - 1


def rolling_volatility(returns: pd.DataFrame, window: int, annualization: int) -> pd.DataFrame:
    """Annualised volatility: daily standard deviation over `window` days x sqrt(252)."""
    return returns.rolling(window, min_periods=window).std() * np.sqrt(annualization)


def relative_strength(return_window: pd.DataFrame, volatility: pd.DataFrame) -> pd.DataFrame:
    """Risk-adjusted return: trailing 20d return / trailing 20d annualised volatility.

    A bank that rose 3% calmly scores higher than one that rose 3% while
    swinging wildly. Zero volatility gives a blank instead of infinity.
    """
    return return_window / volatility.replace(0, np.nan)


def basket_return(returns: pd.DataFrame) -> pd.Series:
    """Equal-weight SG-bank basket: the simple average of the three daily returns."""
    return returns.mean(axis=1)


def rolling_beta(returns: pd.DataFrame, window: int) -> pd.DataFrame:
    """How strongly each bank moves with the basket: Cov(bank, basket) / Var(basket).

    Beta 1.0 = moves in line with the basket; 1.2 = moves 20% more; 0.8 = 20% less.
    """
    basket = basket_return(returns)
    var = basket.rolling(window, min_periods=window).var()
    out = {t: returns[t].rolling(window, min_periods=window).cov(basket) / var for t in returns.columns}
    return pd.DataFrame(out, index=returns.index)


def pair_label(a: str, b: str) -> str:
    return f"{a}|{b}"


def pairs(columns) -> list[tuple[str, str]]:
    return list(combinations(columns, 2))


def rolling_correlations(returns: pd.DataFrame, window: int) -> pd.DataFrame:
    """Rolling correlation of daily returns for each pair of banks, plus their average.

    +1 = always move together, 0 = unrelated, -1 = always move opposite.
    """
    out = {
        pair_label(a, b): returns[a].rolling(window, min_periods=window).corr(returns[b])
        for a, b in pairs(returns.columns)
    }
    df = pd.DataFrame(out, index=returns.index)
    df["average"] = df.mean(axis=1, skipna=False)
    return df


@dataclass
class Indicators:
    """Every rolling metric, as full daily histories (one row per trading day)."""

    prices: pd.DataFrame
    returns: pd.DataFrame
    cumulative: dict[int, pd.DataFrame]  # {5: ..., 20: ..., 60: ...}
    volatility: pd.DataFrame
    rs: pd.DataFrame
    beta: pd.DataFrame
    corr_short: pd.DataFrame  # 20-day, pairs + "average"
    corr_long: pd.DataFrame  # 60-day, pairs + "average"
    short_window: int
    long_window: int

    @property
    def tickers(self) -> list[str]:
        return list(self.prices.columns)

    def to_frame(self) -> pd.DataFrame:
        """One wide table (date x metric) for saving and for notebooks."""
        parts = {}
        for days, df in self.cumulative.items():
            for t in df.columns:
                parts[f"ret_{days}d|{t}"] = df[t]
        for name, df in (("vol", self.volatility), ("rs", self.rs), (f"beta_{self.long_window}d", self.beta)):
            for t in df.columns:
                parts[f"{name}|{t}"] = df[t]
        for name, df in ((f"corr_{self.short_window}d", self.corr_short), (f"corr_{self.long_window}d", self.corr_long)):
            for c in df.columns:
                parts[f"{name}|{c}"] = df[c]
        out = pd.DataFrame(parts, index=self.prices.index)
        out.index.name = "date"
        return out


def compute(prices: pd.DataFrame, returns: pd.DataFrame, settings: Settings) -> Indicators:
    m = settings.section("metrics")
    short, long_ = int(m["short_window"]), int(m["long_window"])
    vol_window, ann = int(m["volatility_window"]), int(m["annualization_factor"])
    horizons = [int(h) for h in m.get("return_horizons", [5, 20, 60])]

    # Returns start one day after prices; reindex so every table shares the same dates.
    returns = returns.reindex(prices.index)
    cumulative = {h: cumulative_return(prices, h) for h in sorted(set(horizons) | {short})}
    vol = rolling_volatility(returns, vol_window, ann)
    rs = relative_strength(cumulative[short], vol)
    return Indicators(
        prices=prices,
        returns=returns,
        cumulative=cumulative,
        volatility=vol,
        rs=rs,
        beta=rolling_beta(returns, long_),
        corr_short=rolling_correlations(returns, short),
        corr_long=rolling_correlations(returns, long_),
        short_window=short,
        long_window=long_,
    )
