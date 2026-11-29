import numpy as np
import pandas as pd
import pytest

from conftest import make_market
from straits_gauge.data_loader import build_processed, normalize
from straits_gauge.indicators import (
    basket_return,
    compute,
    cumulative_return,
    relative_strength,
    rolling_beta,
    rolling_correlations,
    rolling_volatility,
)


@pytest.fixture
def data():
    frames = {t: normalize(df) for t, df in make_market().items()}
    prices, returns, _ = build_processed(frames, "adj_close")
    return prices, returns


@pytest.fixture
def ind(data, settings):
    return compute(*data, settings)


def test_cumulative_return_matches_formula(data):
    prices, _ = data
    r20 = cumulative_return(prices, 20)
    t = prices.index[100]
    assert r20.loc[t, "D05.SI"] == pytest.approx(prices["D05.SI"].iloc[100] / prices["D05.SI"].iloc[80] - 1)
    assert r20.iloc[:20].isna().all().all()  # not enough history yet


def test_volatility_matches_formula(data):
    _, returns = data
    vol = rolling_volatility(returns, 20, 252)
    window = returns["O39.SI"].iloc[30:50]
    assert vol["O39.SI"].iloc[49] == pytest.approx(window.std(ddof=1) * np.sqrt(252))
    assert vol.iloc[:19].isna().all().all()


def test_volatility_of_flat_prices_is_zero_and_rs_blank():
    idx = pd.bdate_range("2024-01-01", periods=40)
    returns = pd.DataFrame({"A": 0.0, "B": 0.0}, index=idx)
    vol = rolling_volatility(returns, 20, 252)
    assert vol.iloc[-1].tolist() == [0.0, 0.0]
    rs = relative_strength(pd.DataFrame({"A": 0.01, "B": 0.02}, index=idx), vol)
    assert rs.iloc[-1].isna().all()  # no divide-by-zero infinity


def test_relative_strength_is_return_over_volatility(ind):
    t = ind.prices.index[-1]
    assert ind.rs.loc[t, "U11.SI"] == pytest.approx(
        ind.cumulative[20].loc[t, "U11.SI"] / ind.volatility.loc[t, "U11.SI"]
    )


def test_beta_matches_formula(data):
    _, returns = data
    beta = rolling_beta(returns, 60)
    basket = basket_return(returns)
    w = slice(200, 260)
    expected = np.cov(returns["D05.SI"].iloc[w], basket.iloc[w], ddof=1)[0, 1] / basket.iloc[w].var(ddof=1)
    assert beta["D05.SI"].iloc[259] == pytest.approx(expected)


def test_betas_to_equal_weight_basket_average_one(ind):
    # Maths fact: the average beta of the members of an equal-weight basket is exactly 1
    assert ind.beta.dropna().mean(axis=1).to_numpy() == pytest.approx(1.0)


def test_correlation_of_identical_series_is_one():
    idx = pd.bdate_range("2024-01-01", periods=30)
    x = np.random.default_rng(1).normal(0, 0.01, 30)
    corr = rolling_correlations(pd.DataFrame({"A": x, "B": x, "C": -x}, index=idx), 20)
    assert corr["A|B"].iloc[-1] == pytest.approx(1.0)
    assert corr["A|C"].iloc[-1] == pytest.approx(-1.0)
    assert corr["average"].iloc[-1] == pytest.approx(-1 / 3)


def test_correlation_columns(ind):
    assert list(ind.corr_short.columns) == ["D05.SI|O39.SI", "D05.SI|U11.SI", "O39.SI|U11.SI", "average"]


def test_no_look_ahead(data, settings):
    """Every metric on day t must be identical whether or not later days exist."""
    prices, returns = data
    full = compute(prices, returns, settings).to_frame()
    cut_at = prices.index[900]
    partial = compute(prices.loc[:cut_at], returns.loc[:cut_at], settings).to_frame()
    pd.testing.assert_frame_equal(full.loc[:cut_at], partial)


def test_future_shock_does_not_change_the_past(data, settings):
    prices, returns = data
    shocked_prices = prices.copy()
    shocked_prices.iloc[901:] *= 1.5
    shocked_returns = shocked_prices.pct_change().iloc[1:]
    a = compute(prices, returns, settings).to_frame().iloc[:901]
    b = compute(shocked_prices, shocked_returns, settings).to_frame().iloc[:901]
    pd.testing.assert_frame_equal(a, b)


def test_to_frame_has_every_metric(ind):
    cols = ind.to_frame().columns
    for name in ["ret_5d|D05.SI", "ret_60d|U11.SI", "vol|O39.SI", "rs|D05.SI", "beta_60d|U11.SI",
                 "corr_20d|average", "corr_60d|D05.SI|O39.SI"]:
        assert name in cols
