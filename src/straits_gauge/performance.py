"""Milestone 5: performance metrics, out-of-sample / walk-forward views, report, charts.

Out-of-sample: the last 12 months (settings: backtest.out_of_sample_months)
are reported separately. The rule and its settings were fixed before looking at
results, and nothing is tuned on any period, so the out-of-sample numbers are a
fair "unseen data" check.

Walk-forward: performance is also shown year by year. Each year's trades used
only data available at the time, so this shows whether results are steady or
come from one lucky stretch.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from straits_gauge.backtest import Backtest
from straits_gauge.config import Settings

TRADING_DAYS = 252
DISCLAIMER = "Research only, not investment advice. Past backtest results do not predict future returns."


# --------------------------------------------------------------------------
# Metrics for one equity curve
# --------------------------------------------------------------------------


@dataclass
class Metrics:
    start: str
    end: str
    total_return: float
    cagr: float
    volatility: float
    sharpe: float
    sortino: float
    max_drawdown: float
    max_drawdown_date: str


def _nan_if(cond: bool, value: float) -> float:
    return float("nan") if cond else float(value)


def metrics(equity: pd.Series, risk_free: float = 0.0) -> Metrics:
    equity = equity.dropna()
    rets = equity.pct_change().dropna()
    total = equity.iloc[-1] / equity.iloc[0] - 1
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    excess = rets - risk_free / TRADING_DAYS
    vol = rets.std(ddof=1) * math.sqrt(TRADING_DAYS) if len(rets) > 1 else float("nan")
    downside = math.sqrt((np.minimum(excess, 0) ** 2).mean()) * math.sqrt(TRADING_DAYS) if len(rets) else float("nan")
    dd = equity / equity.cummax() - 1
    return Metrics(
        start=f"{equity.index[0]:%Y-%m-%d}",
        end=f"{equity.index[-1]:%Y-%m-%d}",
        total_return=float(total),
        cagr=_nan_if(years <= 0, (1 + total) ** (1 / years) - 1 if years > 0 else 0),
        volatility=float(vol),
        sharpe=_nan_if(not vol, excess.mean() * TRADING_DAYS / vol if vol else 0),
        sortino=_nan_if(not downside, excess.mean() * TRADING_DAYS / downside if downside else 0),
        max_drawdown=float(dd.min()),
        max_drawdown_date=f"{dd.idxmin():%Y-%m-%d}",
    )


def slice_from(equity: pd.Series, start, end=None) -> pd.Series:
    """Equity from the last close on or before `start` (the base) up to `end`."""
    start = pd.Timestamp(start)
    base = equity.index[equity.index <= start]
    first = base[-1] if len(base) else equity.index[0]
    out = equity.loc[first:]
    return out.loc[: pd.Timestamp(end)] if end is not None else out


# --------------------------------------------------------------------------
# Strategy-specific statistics
# --------------------------------------------------------------------------


@dataclass
class TradingStats:
    rebalances: int
    weekly_win_rate: float  # share of weekly holding periods with a positive return
    weeks_beating_benchmark: float  # share of weeks the strategy beat the benchmark
    average_weekly_return: float  # "average trade return": mean return per weekly holding period
    annual_turnover: float  # one-way, excluding the first purchase
    total_costs_sgd: float
    realized_pnl_sgd: float
    unrealized_pnl_sgd: float


def trading_stats(bt: Backtest) -> TradingStats:
    s = bt.strategy_net
    eq, bench = s.equity, bt.benchmark_net.equity
    marks = list(s.rebalance_dates) + [eq.index[-1]]
    marks = sorted(set(marks))
    strat_p = eq.reindex(marks).pct_change().dropna()
    bench_p = bench.reindex(marks).pct_change().dropna()

    trades = s.trades
    later = trades[trades["date"] > s.rebalance_dates[0]] if len(trades) else trades
    traded_value = later["value"].abs().sum() if len(later) else 0.0
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    one_way = traded_value / 2 / eq.mean() / years if years > 0 else float("nan")
    return TradingStats(
        rebalances=len(s.rebalance_dates),
        weekly_win_rate=float((strat_p > 0).mean()) if len(strat_p) else float("nan"),
        weeks_beating_benchmark=float((strat_p > bench_p).mean()) if len(strat_p) else float("nan"),
        average_weekly_return=float(strat_p.mean()) if len(strat_p) else float("nan"),
        annual_turnover=float(one_way),
        total_costs_sgd=float(s.total_costs),
        realized_pnl_sgd=float(s.realized_pnl),
        unrealized_pnl_sgd=float(s.unrealized_pnl),
    )


# --------------------------------------------------------------------------
# Periods: full, in-sample, out-of-sample, year by year, rolling 12 months
# --------------------------------------------------------------------------

SERIES = ["strategy_net", "benchmark_net", "strategy_gross", "benchmark_gross"]


def period_table(eq: pd.DataFrame, periods: dict[str, tuple], rf: float) -> dict[str, dict[str, Metrics]]:
    out = {}
    for name, (a, z) in periods.items():
        out[name] = {col: metrics(slice_from(eq[col], a, z), rf) for col in SERIES}
    return out


def calendar_years(eq: pd.DataFrame) -> dict[str, tuple]:
    years = {}
    for y in sorted(set(eq.index.year)):
        start = pd.Timestamp(f"{y - 1}-12-31")
        end = pd.Timestamp(f"{y}-12-31")
        label = str(y) + (" (part)" if eq.index[0].year == y or eq.index[-1] < end else "")
        years[label] = (start, end)
    return years


def rolling_12m(eq: pd.DataFrame) -> pd.DataFrame:
    r = pd.DataFrame(
        {
            "strategy_net": eq["strategy_net"].pct_change(TRADING_DAYS, fill_method=None),
            "benchmark_net": eq["benchmark_net"].pct_change(TRADING_DAYS, fill_method=None),
        }
    ).dropna()
    r["difference"] = r["strategy_net"] - r["benchmark_net"]
    return r


@dataclass
class Report:
    bt: Backtest
    oos_start: str
    periods: dict  # name -> {series -> Metrics}
    years: dict
    stats: TradingStats
    rolling: pd.DataFrame
    risk_free: float
    sensitivity: pd.DataFrame | None = None

    def summary(self) -> dict:
        def m(x):
            return {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in asdict(x).items()}

        return {
            "start": f"{self.bt.start:%Y-%m-%d}",
            "end": f"{self.bt.end:%Y-%m-%d}",
            "out_of_sample_start": self.oos_start,
            "execution": self.bt.execution,
            "cost_per_side": self.bt.cost_rate,
            "risk_free_rate": self.risk_free,
            "periods": {p: {s: m(v) for s, v in d.items()} for p, d in self.periods.items()},
            "years": {p: {s: m(v) for s, v in d.items()} for p, d in self.years.items()},
            "trading": m(self.stats),
            "rolling_12m_share_beating_benchmark": (
                float((self.rolling["difference"] > 0).mean()) if len(self.rolling) else None
            ),
            "sensitivity": (
                None if self.sensitivity is None
                else json.loads(self.sensitivity.to_json(orient="records"))
            ),
            "latest_ranking": self.bt.rebalances[-1].labels if self.bt.rebalances else None,
            "latest_signal_date": f"{self.bt.rebalances[-1].signal_date:%Y-%m-%d}" if self.bt.rebalances else None,
        }


def build_report(bt: Backtest, settings: Settings) -> Report:
    b = settings.section("backtest")
    rf = float(b.get("risk_free_rate", 0.0))
    months = int(b.get("out_of_sample_months", 12))
    eq = bt.equity
    oos_start = bt.end - pd.DateOffset(months=months)
    periods = {
        "Full period": (bt.start, bt.end),
        "In-sample": (bt.start, oos_start),
        f"Out-of-sample (last {months} months)": (oos_start, bt.end),
    }
    return Report(
        bt=bt,
        oos_start=f"{oos_start:%Y-%m-%d}",
        periods=period_table(eq, periods, rf),
        years=period_table(eq, calendar_years(eq), rf),
        stats=trading_stats(bt),
        rolling=rolling_12m(eq),
        risk_free=rf,
    )


# --------------------------------------------------------------------------
# Text output
# --------------------------------------------------------------------------


def p(x, plus=True) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    return f"{x * 100:+.1f}%" if plus else f"{x * 100:.1f}%"


def f2(x) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.2f}"


def markdown(rep: Report, names: dict[str, str]) -> str:
    bt, st = rep.bt, rep.stats
    lines = [
        "# Straits Gauge - backtest report",
        "",
        f"Period: {bt.start:%d %b %Y} to {bt.end:%d %b %Y}. Out-of-sample from {rep.oos_start}.",
        "",
        "**Rule:** every week, rank DBS/OCBC/UOB by 20-day return / 20-day volatility using data up to the "
        "last trading day of the week; on the next trading day hold 45% Strong / 30% Neutral / 25% Weak.",
        f"**Benchmark:** one-third in each bank, bought on the same day and held.",
        f"**Execution:** {bt.execution.replace('_', ' ')}. **Costs:** {bt.cost_rate * 100:.2f}% per side "
        f"(commission + slippage). **Risk-free rate** for Sharpe/Sortino: {rep.risk_free * 100:.1f}%.",
        "",
    ]
    header = "| Period | | Total return | CAGR | Volatility | Sharpe | Sortino | Max drawdown |"
    sep = "|---|---|---|---|---|---|---|---|"
    label = {"strategy_net": "Strategy (net)", "benchmark_net": "Benchmark (net)",
             "strategy_gross": "Strategy (gross)", "benchmark_gross": "Benchmark (gross)"}
    for title, table in (("Results", rep.periods), ("Year by year (walk-forward check)", rep.years)):
        lines += [f"## {title}", "", header, sep]
        for period, d in table.items():
            for s in SERIES if title == "Results" else ["strategy_net", "benchmark_net"]:
                m = d[s]
                lines.append(
                    f"| {period} | {label[s]} | {p(m.total_return)} | {p(m.cagr)} | {p(m.volatility, False)} "
                    f"| {f2(m.sharpe)} | {f2(m.sortino)} | {p(m.max_drawdown)} |"
                )
            diff = d["strategy_net"].total_return - d["benchmark_net"].total_return
            lines.append(f"| {period} | **Strategy - benchmark (net)** | **{p(diff)}** | | | | | |")
        lines.append("")
    roll = rep.rolling
    share = (roll["difference"] > 0).mean() if len(roll) else float("nan")
    lines += [
        "## Trading",
        "",
        f"- Rebalances: {st.rebalances}",
        f"- Weekly win rate (weeks with a positive return): {p(st.weekly_win_rate, False)}",
        f"- Weeks the strategy beat the benchmark: {p(st.weeks_beating_benchmark, False)}",
        f"- Average weekly return (average trade return): {p(st.average_weekly_return)}",
        f"- Turnover: {p(st.annual_turnover, False)} of the portfolio per year (one-way, excluding the first purchase)",
        f"- Total costs paid: SGD {st.total_costs_sgd:,.0f} on SGD {bt.strategy_net.equity.iloc[0]:,.0f} starting capital",
        f"- Realised P&L: SGD {st.realized_pnl_sgd:,.0f}; unrealised P&L: SGD {st.unrealized_pnl_sgd:,.0f}",
        f"- Rolling 12 months: the strategy was ahead of the benchmark in {p(share, False)} of windows",
        "",
    ]
    if rep.bt.rebalances:
        last = rep.bt.rebalances[-1]
        order = sorted(last.labels, key=lambda t: {"Strong": 0, "Neutral": 1, "Weak": 2}[last.labels[t]])
        when = "next trading day" if last.exec_date is None else f"{last.exec_date:%d %b %Y}"
        lines += [
            "## Latest ranking",
            "",
            f"Signal date {last.signal_date:%d %b %Y}, traded {when}: "
            + ", ".join(f"{names.get(t, t)} {last.labels[t]} {last.weights[t] * 100:.0f}%" for t in order),
            "",
        ]
    if rep.sensitivity is not None and len(rep.sensitivity):
        from straits_gauge.sensitivity import markdown_table

        lines += [markdown_table(rep.sensitivity)]
    lines += [
        "## Limitations",
        "",
        "- Fractional shares are assumed; SGX board lots (100 shares) are ignored.",
        "- Prices are dividend-adjusted (Yahoo Adj Close), so dividends are treated as reinvested without tax.",
        "- Survivorship: the three banks were chosen today; a 2021 investor would likely have picked the same "
        "three, but the result is still for a hand-picked universe.",
        "- Yahoo Finance is an unofficial free source and can have gaps (e.g. 23 Nov 2026 is missing).",
        "- Costs are a flat percentage; real brokerage minimums and bid-ask spreads vary.",
        "- About six years of weekly data is a short sample; differences of a few percent can be luck.",
        "",
        f"_{DISCLAIMER}_",
    ]
    return "\n".join(lines)


def telegram_text(rep: Report, names: dict[str, str], extra: str = "") -> str:
    bt = rep.bt
    full, oos = list(rep.periods.values())[0], list(rep.periods.values())[2]
    oos_name = list(rep.periods)[2]

    def block(title, d):
        s, b = d["strategy_net"], d["benchmark_net"]
        diff = s.total_return - b.total_return
        verdict = "ahead" if diff > 0 else "behind"
        return [
            title,
            f"Strategy {p(s.total_return)} vs benchmark {p(b.total_return)} ({p(diff)}, {verdict})",
            f"Sharpe {f2(s.sharpe)} vs {f2(b.sharpe)}; max drawdown {p(s.max_drawdown)} vs {p(b.max_drawdown)}",
        ]

    lines = [f"STRAITS GAUGE - WEEKLY BACKTEST ({bt.end:%d %b %Y})", "",
             "Weekly 45/30/25 rotation vs equal-weight hold, after costs "
             f"({bt.cost_rate * 100:.2f}% per side)", ""]
    lines += block(f"Full period ({bt.start:%b %Y} - {bt.end:%b %Y}):", full) + [""]
    lines += block(f"{oos_name}:", oos) + [""]
    gross_diff = full["strategy_gross"].total_return - full["benchmark_gross"].total_return
    lines.append(f"Before costs the gap would be {p(gross_diff)}; costs paid SGD {rep.stats.total_costs_sgd:,.0f}.")
    if bt.rebalances:
        last = bt.rebalances[-1]
        order = sorted(last.labels, key=lambda t: {"Strong": 0, "Neutral": 1, "Weak": 2}[last.labels[t]])
        lines += ["", f"This week's ranking ({last.signal_date:%d %b}): "
                  + ", ".join(f"{names.get(t, t)} {last.weights[t] * 100:.0f}%" for t in order)]
    if rep.sensitivity is not None and len(rep.sensitivity):
        from straits_gauge.sensitivity import telegram_line

        lines += ["", telegram_line(rep.sensitivity)]
    if extra:
        lines += ["", extra]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Charts and saving
# --------------------------------------------------------------------------


def save_charts(rep: Report, out: Path, names: dict[str, str]) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    eq = rep.bt.equity
    oos = pd.Timestamp(rep.oos_start)
    paths = []

    def finish(fig, ax, name, title):
        ax.set_title(title, loc="left", fontsize=12)
        ax.axvline(oos, color="#888", lw=1, ls="--")
        ax.text(oos, ax.get_ylim()[1], " out-of-sample", va="top", fontsize=8, color="#555")
        ax.grid(alpha=0.3)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        fig.tight_layout()
        path = out / name
        fig.savefig(path, dpi=130)
        plt.close(fig)
        paths.append(path)

    colors = {"strategy_net": "#1f5fae", "strategy_gross": "#8fb4e3", "benchmark_net": "#d0621d",
              "benchmark_gross": "#f0b48a"}
    label = {"strategy_net": "Strategy (after costs)", "strategy_gross": "Strategy (before costs)",
             "benchmark_net": "Benchmark (after costs)", "benchmark_gross": "Benchmark (before costs)"}

    fig, ax = plt.subplots(figsize=(10, 5))
    for col in ["strategy_gross", "benchmark_gross", "strategy_net", "benchmark_net"]:
        ax.plot(eq.index, eq[col] / eq[col].iloc[0] * 100, color=colors[col], lw=1.6 if "net" in col else 1,
                label=label[col])
    ax.set_ylabel("Value of 100 invested")
    ax.legend(frameon=False)
    finish(fig, ax, "equity.png", "Strategy vs equal-weight benchmark")

    fig, ax = plt.subplots(figsize=(10, 4))
    for col in ["strategy_net", "benchmark_net"]:
        dd = eq[col] / eq[col].cummax() - 1
        ax.plot(dd.index, dd * 100, color=colors[col], lw=1.2, label=label[col])
    ax.set_ylabel("Drop from previous peak (%)")
    ax.legend(frameon=False)
    finish(fig, ax, "drawdown.png", "Drawdowns")

    roll = rep.rolling
    if len(roll):
        fig, ax = plt.subplots(figsize=(10, 4))
        ax.fill_between(roll.index, roll["difference"] * 100, 0, where=roll["difference"] >= 0, color="#1f5fae",
                        alpha=0.5, label="Strategy ahead")
        ax.fill_between(roll.index, roll["difference"] * 100, 0, where=roll["difference"] < 0, color="#d0621d",
                        alpha=0.5, label="Strategy behind")
        ax.axhline(0, color="#333", lw=0.8)
        ax.set_ylabel("Strategy minus benchmark (%)")
        ax.legend(frameon=False)
        finish(fig, ax, "rolling_12m.png", "Rolling 12-month return difference (after costs)")

    w = rep.bt.strategy_net.weights
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.stackplot(w.index, [w[c] * 100 for c in w.columns], labels=[names.get(c, c) for c in w.columns],
                 colors=["#1f5fae", "#d0621d", "#3a9a5b"], alpha=0.8)
    ax.set_ylabel("Weight (%)")
    ax.set_ylim(0, 100)
    ax.legend(frameon=False, loc="lower left", ncol=3)
    finish(fig, ax, "weights.png", "Strategy weights over time")
    return paths


def save_all(rep: Report, settings: Settings, charts: bool = True) -> Path:
    out = settings.path("backtest_dir")
    out.mkdir(parents=True, exist_ok=True)
    names = {s.ticker: s.short_name for s in settings.universe}
    bt = rep.bt
    bt.equity.to_csv(out / "equity.csv", date_format="%Y-%m-%d", index_label="date")
    bt.strategy_net.trades.to_csv(out / "trades.csv", index=False, date_format="%Y-%m-%d")
    bt.strategy_net.weights.to_csv(out / "weights.csv", date_format="%Y-%m-%d", index_label="date")
    rep.rolling.to_csv(out / "rolling_12m.csv", date_format="%Y-%m-%d", index_label="date")
    pd.DataFrame(
        [{"signal_date": r.signal_date, "exec_date": r.exec_date, **{f"{t}": r.labels[t] for t in r.labels}}
         for r in bt.rebalances]
    ).to_csv(out / "rankings.csv", index=False, date_format="%Y-%m-%d")
    if rep.sensitivity is not None:
        rep.sensitivity.to_csv(out / "sensitivity.csv", index=False)
    (out / "summary.json").write_text(json.dumps(rep.summary(), indent=2), encoding="utf-8")
    (out / "report.md").write_text(markdown(rep, names), encoding="utf-8")
    if charts:
        save_charts(rep, out, names)
    return out
