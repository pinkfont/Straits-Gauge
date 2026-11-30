"""Sensitivity check: does the backtest's conclusion depend on one setting?

This is NOT a search for a better strategy. The list of variations below was
fixed before any of them were run, each one changes a single thing from the
main rule (except the last, a common monthly/60-day combination), and none of
them replaces the main rule. If the conclusion ("no edge after costs") holds
across all of them, it doesn't hinge on our particular choices.

Note: the last 12 months were already seen when the main rule's results came
out, so the out-of-sample column here is a consistency check, not a clean test.
"""

from __future__ import annotations

import copy
import math

import pandas as pd

from straits_gauge.backtest import run_backtest
from straits_gauge.config import Settings
from straits_gauge.performance import metrics, slice_from, trading_stats

VARIANTS: list[tuple[str, dict]] = [
    ("Main rule (weekly, 20-day, next close, 0.15%)", {}),
    ("Monthly instead of weekly", {"rebalance_frequency": "monthly"}),
    ("60-day lookback instead of 20", {"lookback_days": 60, "volatility_days": 60}),
    ("Trade at next open instead of close", {"execution_price": "next_open"}),
    ("Only trade when the ranking changes", {"trade_only_on_ranking_change": True}),
    ("Stronger tilt: 60 / 25 / 15", {"strong_weight": 0.60, "neutral_weight": 0.25, "weak_weight": 0.15}),
    ("Double costs (0.30% per side)", {"commission_bps": 20, "slippage_bps": 10}),
    ("Monthly + 60-day lookback", {"rebalance_frequency": "monthly", "lookback_days": 60, "volatility_days": 60}),
]


def with_overrides(settings: Settings, overrides: dict) -> Settings:
    s = copy.deepcopy(settings)
    s.raw["backtest"].update(overrides)
    return s


def run_sensitivity(
    prices: pd.DataFrame, returns: pd.DataFrame, settings: Settings, ohlcv: pd.DataFrame | None = None
) -> pd.DataFrame:
    b = settings.section("backtest")
    rf = float(b.get("risk_free_rate", 0.0))
    months = int(b.get("out_of_sample_months", 12))
    rows = []
    for name, over in VARIANTS:
        bt = run_backtest(prices, returns, with_overrides(settings, over), ohlcv)
        eq = bt.equity
        full = {c: metrics(eq[c], rf) for c in eq.columns}
        oos_start = bt.end - pd.DateOffset(months=months)
        oos = {c: metrics(slice_from(eq[c], oos_start), rf) for c in ("strategy_net", "benchmark_net")}
        st = trading_stats(bt)
        rows.append(
            {
                "variant": name,
                "start": f"{bt.start:%Y-%m-%d}",
                "strategy_net": full["strategy_net"].total_return,
                "benchmark_net": full["benchmark_net"].total_return,
                "gap_net": full["strategy_net"].total_return - full["benchmark_net"].total_return,
                "gap_gross": full["strategy_gross"].total_return - full["benchmark_gross"].total_return,
                "cagr_gap_net": full["strategy_net"].cagr - full["benchmark_net"].cagr,
                "sharpe_strategy": full["strategy_net"].sharpe,
                "sharpe_benchmark": full["benchmark_net"].sharpe,
                "max_dd_strategy": full["strategy_net"].max_drawdown,
                "max_dd_benchmark": full["benchmark_net"].max_drawdown,
                "oos_gap_net": oos["strategy_net"].total_return - oos["benchmark_net"].total_return,
                "rebalances": st.rebalances,
                "annual_turnover": st.annual_turnover,
                "costs_sgd": st.total_costs_sgd,
            }
        )
    return pd.DataFrame(rows)


def _p(x) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:+.1f}%"


def markdown_table(df: pd.DataFrame) -> str:
    behind = int((df["gap_net"] < 0).sum())
    lines = [
        "## Sensitivity check (robustness, not tuning)",
        "",
        "Each row changes one setting from the main rule. The list was fixed before any row was run, and none "
        "of these replaces the main rule. Gaps are strategy minus benchmark over the full period; "
        "\"Last 12m\" is a consistency check only (that period had already been seen).",
        "",
        "| Variation | Gap after costs | Gap before costs | Last 12m gap (net) | Sharpe strategy / benchmark "
        "| Rebalances | Turnover / yr | Costs (SGD) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for _, r in df.iterrows():
        lines.append(
            f"| {r['variant']} | **{_p(r['gap_net'])}** | {_p(r['gap_gross'])} | {_p(r['oos_gap_net'])} "
            f"| {r['sharpe_strategy']:.2f} / {r['sharpe_benchmark']:.2f} | {int(r['rebalances'])} "
            f"| {r['annual_turnover'] * 100:.0f}% | {r['costs_sgd']:,.0f} |"
        )
    lines += [
        "",
        f"**Strategy behind the benchmark after costs in {behind} of {len(df)} variations.** "
        f"Before costs, the gap ranges from {_p(df['gap_gross'].min())} to {_p(df['gap_gross'].max())}.",
        "",
    ]
    return "\n".join(lines)


def telegram_line(df: pd.DataFrame) -> str:
    behind = int((df["gap_net"] < 0).sum())
    return (
        f"Robustness: behind the benchmark after costs in {behind} of {len(df)} variations "
        f"(gap {_p(df['gap_net'].min())} to {_p(df['gap_net'].max())})."
    )
