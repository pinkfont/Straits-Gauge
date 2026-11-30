import math

import numpy as np
import pandas as pd
import pytest

from conftest import make_market
from straits_gauge import alerts, backtest, performance
from straits_gauge.data_loader import build_processed, normalize
from straits_gauge.data_quality import trading_days


@pytest.fixture(scope="module")
def data():
    frames = {t: normalize(df) for t, df in make_market().items()}
    return build_processed(frames, "adj_close")  # prices, returns, ohlcv


@pytest.fixture
def bt(data, settings):
    prices, returns, ohlcv = data
    return backtest.run_backtest(prices, returns, settings, ohlcv)


# ---- when to rebalance ---------------------------------------------------


def test_signal_days_are_last_trading_day_of_week():
    idx = trading_days("2026-03-30", "2026-04-17")
    sig = backtest.signal_dates(idx)
    # Good Friday 3 Apr 2026 is an SGX holiday, so that week's signal is Thursday 2 Apr
    assert list(sig.strftime("%Y-%m-%d")) == ["2026-04-02", "2026-04-10", "2026-04-17"]


def test_unfinished_week_is_not_a_signal():
    idx = trading_days("2026-11-16", "2026-11-25")  # data ends on a Wednesday
    assert list(backtest.signal_dates(idx).strftime("%Y-%m-%d")) == ["2026-11-20"]


def test_trades_happen_the_next_trading_day(bt, data):
    prices = data[0]
    for r in bt.rebalances:
        if r.exec_date is not None:
            assert prices.index.get_loc(r.exec_date) == prices.index.get_loc(r.signal_date) + 1
    assert bt.rebalances[-1].signal_date == pd.Timestamp("2026-11-27")
    assert bt.pending is not None and bt.pending.exec_date is None  # Friday's signal trades Monday


def test_weights_follow_ranking(bt):
    for r in bt.rebalances:
        by_label = {lab: r.weights[t] for t, lab in r.labels.items()}
        assert by_label == {"Strong": 0.45, "Neutral": 0.30, "Weak": 0.25}


# ---- no look-ahead -------------------------------------------------------


def test_rankings_ignore_future_data(data, settings):
    prices, returns, _ = data
    full = backtest.plan_rebalances(prices, returns, settings)
    cut = prices.index[800]
    part = backtest.plan_rebalances(prices.loc[:cut], returns.loc[:cut], settings)
    done = [r for r in part if r.exec_date is not None]
    for a, b in zip(full, done):
        assert a.signal_date == b.signal_date and a.labels == b.labels


def test_future_shock_does_not_change_past_equity(data, settings):
    prices, returns, ohlcv = data
    shocked = prices.copy()
    shocked.iloc[1000:, 0] *= 3.0
    a = backtest.run_backtest(prices, returns, settings).equity
    b = backtest.run_backtest(shocked, shocked.pct_change().iloc[1:], settings).equity
    cut = prices.index[999]
    pd.testing.assert_frame_equal(a.loc[:cut], b.loc[:cut])


# ---- costs and accounting -------------------------------------------------


def flat_prices(n=10):
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame({"A": 10.0, "B": 20.0}, index=idx)


def test_first_purchase_cost_is_exact():
    px = flat_prices()
    rate, cap = 0.0015, 100_000
    res = backtest.simulate(px, px, {px.index[1]: pd.Series({"A": 0.5, "B": 0.5})}, px.index[0], cap, rate)
    c1 = cap * rate
    expected = cap - (cap - c1) * rate
    assert res.equity.iloc[-1] == pytest.approx(expected)
    assert res.total_costs == pytest.approx((cap - c1) * rate)
    assert res.weights.iloc[-1].sum() == pytest.approx(1 - res.cash.iloc[-1] / res.equity.iloc[-1])


def test_minimum_commission_applies_per_trade():
    px = flat_prices()
    res = backtest.simulate(
        px, px, {px.index[1]: pd.Series({"A": 0.5, "B": 0.5})}, px.index[0], 1_000, 0.0,
        min_commission=25.0, commission_rate=0.0,
    )
    assert res.total_costs == pytest.approx(50.0, rel=0.01)  # two trades x SGD 25


def test_realized_and_unrealized_pnl():
    idx = pd.bdate_range("2024-01-01", periods=4)
    px = pd.DataFrame({"A": [10.0, 10.0, 20.0, 20.0], "B": [10.0, 10.0, 10.0, 10.0]}, index=idx)
    targets = {idx[1]: pd.Series({"A": 1.0, "B": 0.0}), idx[2]: pd.Series({"A": 0.5, "B": 0.5})}
    res = backtest.simulate(px, px, targets, idx[0], 100.0, 0.0)
    # bought 10 A at 10; sold 5 A at 20 -> realised +50; 5 A still held, +10 each -> unrealised +50
    assert res.realized_pnl == pytest.approx(50.0)
    assert res.unrealized_pnl == pytest.approx(50.0)
    assert res.equity.iloc[-1] == pytest.approx(200.0)


def test_gross_beats_net_and_benchmark_trades_once(bt):
    eq = bt.equity
    assert (eq["strategy_gross"] >= eq["strategy_net"] - 1e-6).all()
    assert bt.strategy_gross.total_costs == 0
    assert bt.benchmark_net.trades["date"].nunique() == 1
    assert len(bt.strategy_net.rebalance_dates) == sum(r.exec_date is not None for r in bt.rebalances)


def test_portfolio_holds_target_weights_after_rebalance(bt):
    d = bt.strategy_net.rebalance_dates[50]
    target = next(r.weights for r in bt.rebalances if r.exec_date == d)
    pd.testing.assert_series_equal(bt.strategy_net.weights.loc[d], target, atol=1e-6, check_names=False)


def test_next_open_execution_uses_adjusted_open(data, settings):
    prices, returns, ohlcv = data
    settings.raw["backtest"]["execution_price"] = "next_open"
    bt = backtest.run_backtest(prices, returns, settings, ohlcv)
    t = bt.strategy_net.trades.iloc[0]
    row = ohlcv.loc[(t["date"], t["ticker"])]
    assert t["price"] == pytest.approx(row["open"] * row["adj_close"] / row["close"])


# ---- metrics --------------------------------------------------------------


def test_metrics_on_known_series():
    idx = pd.date_range("2020-01-01", "2022-01-01", freq="D")
    eq = pd.Series(np.linspace(100, 200, len(idx)), index=idx)
    eq.iloc[100] = eq.iloc[99] * 0.9  # one 10% dip
    m = performance.metrics(eq)
    assert m.total_return == pytest.approx(1.0)
    assert m.cagr == pytest.approx(2 ** (1 / ((idx[-1] - idx[0]).days / 365.25)) - 1)
    assert m.max_drawdown == pytest.approx(-0.10, abs=1e-6)


def test_sharpe_formula():
    idx = pd.bdate_range("2024-01-01", periods=300)
    r = pd.Series(np.random.default_rng(3).normal(0.0005, 0.01, 300), index=idx)
    eq = 100 * (1 + r).cumprod()
    m = performance.metrics(eq)
    rets = eq.pct_change().dropna()
    assert m.sharpe == pytest.approx(rets.mean() * 252 / (rets.std() * math.sqrt(252)))


def test_report_periods_and_outputs(bt, settings):
    rep = performance.build_report(bt, settings)
    assert list(rep.periods) == ["Full period", "In-sample", "Out-of-sample (last 12 months)"]
    assert rep.oos_start == "2025-11-27"
    assert "2026 (part)" in rep.years and "2023" in rep.years
    out = performance.save_all(rep, settings, charts=True)
    for f in ["report.md", "summary.json", "equity.csv", "trades.csv", "weights.csv", "rankings.csv",
              "rolling_12m.csv", "equity.png", "drawdown.png", "rolling_12m.png", "weights.png"]:
        assert (out / f).exists(), f
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "Out-of-sample" in md and "Limitations" in md and "not investment advice" in md


def test_telegram_summary(bt, settings):
    rep = performance.build_report(bt, settings)
    text = performance.telegram_text(rep, {"D05.SI": "DBS", "O39.SI": "OCBC", "U11.SI": "UOB"})
    assert text.startswith("STRAITS GAUGE - WEEKLY BACKTEST (27 Nov 2026)")
    assert "Out-of-sample" in text and "after costs" in text and "This week's ranking" in text
    assert len(text) < 4096


def test_weekly_dedup_key():
    a = alerts.backtest_message("x", pd.Timestamp("2026-11-27"))
    b = alerts.backtest_message("x", pd.Timestamp("2026-11-26"))
    c = alerts.backtest_message("x", pd.Timestamp("2026-12-04"))
    assert a.keys == b.keys != c.keys


# ---- variations used by the sensitivity check ----------------------------

from straits_gauge import sensitivity
from straits_gauge.config import ConfigError, validate


def test_monthly_signal_days():
    idx = trading_days("2026-01-01", "2026-04-30")
    got = list(backtest.signal_dates(idx, frequency="monthly").strftime("%Y-%m-%d"))
    assert got == ["2026-01-30", "2026-02-27", "2026-03-31", "2026-04-30"]


def test_only_on_ranking_change_skips_repeat_rankings(data, settings):
    prices, returns, ohlcv = data
    base = backtest.run_backtest(prices, returns, settings, ohlcv)
    settings.raw["backtest"]["trade_only_on_ranking_change"] = True
    lean = backtest.run_backtest(prices, returns, settings, ohlcv)
    assert len(lean.strategy_net.rebalance_dates) < len(base.strategy_net.rebalance_dates)
    by_exec = {r.exec_date: r.labels for r in lean.rebalances}
    labels = [by_exec[d] for d in lean.strategy_net.rebalance_dates]
    assert all(a != b for a, b in zip(labels, labels[1:]))


def test_bad_frequency_is_rejected(settings):
    raw = settings.raw
    raw["backtest"]["rebalance_frequency"] = "daily"
    with pytest.raises(ConfigError):
        validate(raw)


def test_sensitivity_table(data, settings):
    prices, returns, ohlcv = data
    df = sensitivity.run_sensitivity(prices, returns, settings, ohlcv)
    assert list(df["variant"]) == [v[0] for v in sensitivity.VARIANTS]
    # The first row is exactly the main backtest
    bt = backtest.run_backtest(prices, returns, settings, ohlcv)
    eq = bt.equity
    main_gap = (eq["strategy_net"].iloc[-1] / eq["strategy_net"].iloc[0]) - (
        eq["benchmark_net"].iloc[-1] / eq["benchmark_net"].iloc[0])
    assert df.loc[0, "gap_net"] == pytest.approx(main_gap)
    # Double costs costs more; monthly trades less; 60-day starts later
    assert df.loc[6, "costs_sgd"] > df.loc[0, "costs_sgd"]
    assert df.loc[1, "rebalances"] < df.loc[0, "rebalances"]
    assert df.loc[2, "start"] > df.loc[0, "start"]
    # The original settings were not changed by the variations
    assert settings.raw["backtest"]["rebalance_frequency"] == "weekly"
    md = sensitivity.markdown_table(df)
    assert "not tuning" in md and md.count("\n| ") == len(df) + 1
