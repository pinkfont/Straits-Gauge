"""Turns the daily gauge numbers into the plain-text Straits Gauge report.

The same text is printed by `python -m straits_gauge.main gauge` and, from
sent to Telegram by the daily job.
"""

from __future__ import annotations

import math

import pandas as pd

from straits_gauge.signals import Gauge

DISCLAIMER = "Research signal only, not investment advice."


def pct(x: float, digits: int = 1) -> str:
    return "n/a" if x is None or math.isnan(x) else f"{x * 100:+.{digits}f}%"


def plain_pct(x: float, digits: int = 1) -> str:
    return "n/a" if x is None or math.isnan(x) else f"{x * 100:.{digits}f}%"


def num(x: float, digits: int = 2) -> str:
    return "n/a" if x is None or math.isnan(x) else f"{x:.{digits}f}"


def since_text(g: Gauge) -> str:
    """'last close', or the date of the last report if trading days were missed since then."""
    return f"your last report ({pd.Timestamp(g.compared_with):%d %b %Y})" if g.days_skipped else "last close"


def changes(g: Gauge) -> list[str]:
    """Plain-English lines about what changed since the comparison day."""
    out = []
    if g.regime_changed:
        out.append(f"Regime changed: {g.previous_regime} -> {g.regime}")
    if g.ranking_changed and g.previous_labels:
        for b in g.banks:
            before = g.previous_labels.get(b.ticker)
            if before != b.label:
                out.append(f"{b.name}: {before} -> {b.label}")
    return out


def format_gauge(g: Gauge) -> str:
    s, l = g.short_window, g.long_window
    lines = [f"STRAITS GAUGE - {pd.Timestamp(g.date):%d %b %Y}", ""]
    for b in g.banks:
        r = b.returns
        lines += [
            f"{b.name} ({b.ticker})",
            f"{s}d return: {pct(r.get(s, float('nan')))}"
            + (f"  (5d {pct(r[5])}, {l}d {pct(r[l])})" if 5 in r and l in r else ""),
            f"{s}d volatility: {plain_pct(b.volatility)}",
            f"Relative strength: {b.label or 'n/a'} ({num(b.rs)})",
            f"{l}d beta: {num(b.beta)}",
            "",
        ]
    pair_text = "  ".join(f"{k} {num(v)}" for k, v in g.corr_short.items())
    lines += [
        f"Average {s}d correlation: {num(g.avg_corr_short)}  ({l}d: {num(g.avg_corr_long)})",
        f"Pairs: {pair_text}",
        f"Regime: {g.regime or 'n/a'}",
    ]
    if g.regime_long and g.regime_long != g.regime:
        lines.append(f"({l}d regime: {g.regime_long} - regime may be shifting)")
    ch = changes(g)
    if ch:
        lines += ["", f"Changes since {since_text(g)}:"] + [f"- {c}" for c in ch]
    lines += [
        "",
        f"Signal: {g.signal.text}",
        f"Confidence: {g.signal.confidence} - research signal only",
    ]
    if g.signal.reasons:
        lines.append("Why: " + "; ".join(g.signal.reasons))
    lines.append(f"Data as of: {g.date} close")
    if g.data_warnings:
        lines.append(f"Data warnings: {len(g.data_warnings)} (run 'validate' for details)")
    lines += ["", DISCLAIMER]
    return "\n".join(lines)
