"""Shared test helpers: a fake Yahoo Finance and a throwaway project folder."""

import shutil

import numpy as np
import pandas as pd
import pytest

from straits_gauge.config import DEFAULT_SETTINGS, load_settings
from straits_gauge.data_quality import trading_days

TICKERS = ["D05.SI", "O39.SI", "U11.SI"]
START_PRICE = {"D05.SI": 30.0, "O39.SI": 12.0, "U11.SI": 28.0}


def make_market(start="2021-01-01", end="2026-11-27", seed=7) -> dict[str, pd.DataFrame]:
    """Fake daily bars on real SGX trading days, shaped exactly like yfinance output."""
    days = trading_days(start, end, "XSES")
    rng = np.random.default_rng(seed)
    market = {}
    for t in TICKERS:
        close = START_PRICE[t] * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(days))))
        open_ = close * (1 + rng.normal(0, 0.003, len(days)))
        high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.01, len(days)))
        low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.01, len(days)))
        idx = pd.DatetimeIndex(days).tz_localize("Asia/Singapore")
        market[t] = pd.DataFrame(
            {
                "Open": open_,
                "High": high,
                "Low": low,
                "Close": close,
                "Adj Close": close * 0.9,  # pretend past dividends lowered adjusted prices
                "Volume": rng.integers(1_000_000, 5_000_000, len(days)).astype(float),
                "Dividends": 0.0,
                "Stock Splits": 0.0,
            },
            index=idx,
        )
    return market


class FakeYahoo:
    """Stands in for yfinance. Records every call so tests can check what was asked for."""

    def __init__(self, market):
        self.market = market
        self.calls = []
        self.fail = set()

    def __call__(self, ticker, start, end):
        self.calls.append((ticker, pd.Timestamp(start), pd.Timestamp(end)))
        if ticker in self.fail:
            raise ConnectionError("Yahoo unreachable")
        df = self.market[ticker]
        days = df.index.tz_localize(None)
        return df[(days >= pd.Timestamp(start)) & (days < pd.Timestamp(end))]


# Saturday 28 Nov 2026, 10am SGT: the latest completed session is Friday 27 Nov
NOW = pd.Timestamp("2026-11-28 10:00", tz="Asia/Singapore")


@pytest.fixture
def settings(tmp_path):
    """A copy of the real settings, pointed at an empty temporary project folder."""
    (tmp_path / "config").mkdir()
    shutil.copy(DEFAULT_SETTINGS, tmp_path / "config" / "settings.yaml")
    return load_settings(tmp_path / "config" / "settings.yaml")


@pytest.fixture
def market():
    return make_market()


@pytest.fixture
def yahoo(market):
    return FakeYahoo(market)
