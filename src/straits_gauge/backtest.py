"""Milestone 5: weekly relative-strength rotation backtest.

The rule (fixed in advance, never tuned on this data):

1. On the last trading day of each week (normally Friday), after the close,
   rank DBS, OCBC and UOB by relative strength:
       20-day return / 20-day annualised volatility
   using only prices up to that day.
2. On the NEXT trading day, rebalance to 45% Strong / 30% Neutral / 25% Weak,
   trading at that day's close (or its open, if settings say next_open).
3. Hold until the next weekly rebalance.

Benchmark: buy 1/3 of each bank on the same first day and never trade again.

Costs: every trade pays commission + slippage on the value traded (default
0.10% + 0.05% = 0.15% per side), with an optional minimum commission.
Results are reported both before costs (gross) and after costs (net).

Simplifications (disclosed in the report):
* fractional shares are allowed (SGX board lots of 100 shares are ignored);
* prices are dividend-adjusted, so dividends are treated as reinvested;
* the universe is fixed to three banks that exist today (survivorship).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from straits_gauge.config import Settings
from straits_gauge.data_quality import trading_days
from straits_gauge.indicators import cumulative_return, relative_strength, rolling_volatility
from straits_gauge.signals import NEUTRAL, STRONG, WEAK, rank_labels


# --------------------------------------------------------------------------
# Signals: when to rebalance, and to what
# --------------------------------------------------------------------------


def signal_dates(index: pd.DatetimeIndex, calendar: str = "XSES", frequency: str = "weekly") -> pd.DatetimeIndex:
    """The last trading day of each week (normally Friday), or of each month.

    A day counts if the next SGX trading day falls in a different week (or
    month). For the very last day in the data we ask the SGX calendar, so a
    Wednesday is not mistaken for the end of an unfinished week.
    """
    if len(index) == 0:
        return index
    nxt = pd.Series(index[1:].append(pd.DatetimeIndex([pd.NaT])), index=index)
    last = index[-1]
    upcoming = trading_days(last + pd.Timedelta(days=1), last + pd.Timedelta(days=14), calendar)
    nxt.iloc[-1] = upcoming[0] if len(upcoming) else last + pd.Timedelta(days=7)
    if frequency == "monthly":
        period = lambda d: (d.year, d.month)
    else:
        period = lambda d: tuple(d.isocalendar()[:2])  # (year, week number)
    ends = [d for d, n in nxt.items() if period(d) != period(n)]
    return pd.DatetimeIndex(ends)


def label_weights(labels: dict[str, str], cfg: dict) -> pd.Series:
    w = {STRONG: cfg["strong_weight"], NEUTRAL: cfg["neutral_weight"], WEAK: cfg["weak_weight"]}
    return pd.Series({t: float(w[lab]) for t, lab in labels.items()})


@dataclass
class Rebalance:
    signal_date: pd.Timestamp
    exec_date: pd.Timestamp | None  # None = not yet traded (signal on the last day of data)
    labels: dict[str, str]
    weights: pd.Series


def plan_rebalances(prices: pd.DataFrame, returns: pd.DataFrame, settings: Settings) -> list[Rebalance]:
    """Each week's ranking (from data up to the signal day) and the day it is traded."""
    b, m = settings.section("backtest"), settings.section("metrics")
    cal = settings.section("data").get("exchange_calendar", "XSES")
    lookback = int(b.get("lookback_days", m["short_window"]))
    vol_days = int(b.get("volatility_days", m["volatility_window"]))
    vol = rolling_volatility(returns.reindex(prices.index), vol_days, int(m["annualization_factor"]))
    rs = relative_strength(cumulative_return(prices, lookback), vol)

    out = []
    dates = prices.index
    for d in signal_dates(dates, cal, b.get("rebalance_frequency", "weekly")):
        labels = rank_labels(rs.loc[d])
        if labels is None:
            continue  # rolling windows not full yet
        pos = dates.get_loc(d)
        exec_date = dates[pos + 1] if pos + 1 < len(dates) else None
        out.append(Rebalance(d, exec_date, labels, label_weights(labels, b)))
    return out


# --------------------------------------------------------------------------
# Portfolio simulation
# --------------------------------------------------------------------------


@dataclass
class SimResult:
    equity: pd.Series  # portfolio value at each close
    weights: pd.DataFrame  # actual weights at each close
    trades: pd.DataFrame  # one row per ticker per rebalance
    cash: pd.Series
    total_costs: float
    realized_pnl: float
    unrealized_pnl: float
    rebalance_dates: list[pd.Timestamp] = field(default_factory=list)


def simulate(
    close: pd.DataFrame,
    exec_px: pd.DataFrame,
    targets: dict[pd.Timestamp, pd.Series],
    start: pd.Timestamp,
    capital: float,
    cost_rate: float,
    min_commission: float = 0.0,
    commission_rate: float = 0.0,
) -> SimResult:
    """Trade into `targets` on their dates; value the portfolio at every close.

    `start` is the day before the first trade: the portfolio is all cash there.
    `cost_rate` = commission + slippage as a fraction of value traded.
    """
    tickers = list(close.columns)
    dates = close.index[close.index >= start]
    shares = pd.Series(0.0, index=tickers)
    avg_cost = pd.Series(0.0, index=tickers)
    cash = float(capital)
    realized = 0.0
    costs_total = 0.0
    equity, cash_hist, wts, trade_rows, reb_dates = {}, {}, {}, [], []

    for d in dates:
        if d in targets:
            px = exec_px.loc[d]
            value = cash + float((shares * px).sum())
            w = targets[d].reindex(tickers).fillna(0.0)

            def cost_of(trade_val: pd.Series) -> pd.Series:
                c = trade_val.abs() * cost_rate
                if min_commission > 0:
                    traded = trade_val.abs() > 1e-9
                    # minimum applies to the commission part only
                    comm = (trade_val.abs() * commission_rate).where(traded, 0.0)
                    c = c + (np.maximum(comm, min_commission) - comm).where(traded, 0.0)
                return c

            # Two passes: size trades, then shrink targets so costs are paid from the portfolio
            trade_val = w * value - shares * px
            c1 = cost_of(trade_val).sum()
            trade_val = w * (value - c1) - shares * px
            c = cost_of(trade_val)
            for t in tickers:
                tv = float(trade_val[t])
                if abs(tv) < 1e-9:
                    continue
                n = tv / px[t]
                if n > 0:  # buy: update average cost
                    avg_cost[t] = (avg_cost[t] * shares[t] + tv) / (shares[t] + n)
                else:  # sell: lock in profit or loss on the shares sold
                    realized += (px[t] - avg_cost[t]) * (-n)
                shares[t] += n
                trade_rows.append(
                    {"date": d, "ticker": t, "side": "BUY" if n > 0 else "SELL", "shares": n,
                     "price": float(px[t]), "value": tv, "cost": float(c[t])}
                )
            cash = value - float((shares * px).sum()) - float(c.sum())
            costs_total += float(c.sum())
            reb_dates.append(d)

        cpx = close.loc[d]
        holdings = shares * cpx
        total = cash + float(holdings.sum())
        equity[d] = total
        cash_hist[d] = cash
        wts[d] = holdings / total if total else holdings * 0

    last_px = close.loc[dates[-1]]
    unrealized = float(((last_px - avg_cost) * shares).sum())
    trades = pd.DataFrame(trade_rows, columns=["date", "ticker", "side", "shares", "price", "value", "cost"])
    return SimResult(
        equity=pd.Series(equity, name="equity"),
        weights=pd.DataFrame(wts).T,
        trades=trades,
        cash=pd.Series(cash_hist, name="cash"),
        total_costs=costs_total,
        realized_pnl=realized,
        unrealized_pnl=unrealized,
        rebalance_dates=reb_dates,
    )


def execution_prices(prices: pd.DataFrame, ohlcv: pd.DataFrame | None, how: str) -> pd.DataFrame:
    """Price each trade is filled at. next_open uses the dividend-adjusted open."""
    if how == "next_close" or ohlcv is None:
        return prices
    o = ohlcv.reset_index()
    adj_open = o.assign(v=o["open"] * o["adj_close"] / o["close"]).pivot(index="date", columns="ticker", values="v")
    adj_open = adj_open.reindex(index=prices.index, columns=prices.columns)
    return adj_open.fillna(prices)  # if an open is missing, fall back to the close


# --------------------------------------------------------------------------
# Running both portfolios, gross and net
# --------------------------------------------------------------------------


@dataclass
class Backtest:
    strategy_net: SimResult
    strategy_gross: SimResult
    benchmark_net: SimResult
    benchmark_gross: SimResult
    rebalances: list[Rebalance]
    pending: Rebalance | None  # the latest ranking, to be traded next trading day
    start: pd.Timestamp
    end: pd.Timestamp
    cost_rate: float
    execution: str

    @property
    def equity(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "strategy_net": self.strategy_net.equity,
                "strategy_gross": self.strategy_gross.equity,
                "benchmark_net": self.benchmark_net.equity,
                "benchmark_gross": self.benchmark_gross.equity,
            }
        )


def run_backtest(
    prices: pd.DataFrame, returns: pd.DataFrame, settings: Settings, ohlcv: pd.DataFrame | None = None
) -> Backtest:
    b = settings.section("backtest")
    capital = float(b.get("initial_capital", 100_000))
    comm = float(b["commission_bps"]) / 10_000
    slip = float(b["slippage_bps"]) / 10_000
    min_comm = float(b.get("min_commission_sgd", 0))
    how = b.get("execution_price", "next_close")

    rebalances = plan_rebalances(prices, returns, settings)
    traded = [r for r in rebalances if r.exec_date is not None]
    if b.get("trade_only_on_ranking_change", False):
        # Skip weeks where the ranking is the same as last time (no top-up trades)
        kept, last = [], None
        for r in traded:
            if r.labels != last:
                kept.append(r)
                last = r.labels
        traded = kept
    if not traded:
        raise ValueError("not enough history to run the backtest (need at least a few weeks after the 20-day window)")
    pending = rebalances[-1] if rebalances[-1].exec_date is None else None

    px_exec = execution_prices(prices, ohlcv, how)
    first_exec = traded[0].exec_date
    start = prices.index[prices.index.get_loc(first_exec) - 1]  # all cash at this close
    strat_targets = {r.exec_date: r.weights for r in traded}
    equal = pd.Series(1.0 / prices.shape[1], index=prices.columns)
    bench_targets = {first_exec: equal}

    def sim(targets, rate, mc):
        return simulate(prices, px_exec, targets, start, capital, rate, mc, comm if rate else 0.0)

    return Backtest(
        strategy_net=sim(strat_targets, comm + slip, min_comm),
        strategy_gross=sim(strat_targets, 0.0, 0.0),
        benchmark_net=sim(bench_targets, comm + slip, min_comm),
        benchmark_gross=sim(bench_targets, 0.0, 0.0),
        rebalances=rebalances,
        pending=pending,
        start=start,
        end=prices.index[-1],
        cost_rate=comm + slip,
        execution=how,
    )
