"""Correlation regime: are the three banks moving together or apart?

Uses the average of the three pairwise 20-day return correlations.

    above 0.85      High sector correlation   banks moving together; relative signals less reliable
    0.60 to 0.85    Normal differentiation    stock-specific differences may be meaningful
    below 0.60      Low correlation / divergence  investigate drivers; treat signals cautiously

The thresholds live in settings.yaml. They are starting defaults, not tuned values.
"""

from __future__ import annotations

import math

import pandas as pd

HIGH = "High sector correlation"
NORMAL = "Normal differentiation"
LOW = "Low correlation / divergence"

INTERPRETATION = {
    HIGH: "Banks are moving together; relative-value signals are less reliable.",
    NORMAL: "Stock-specific differences may be meaningful.",
    LOW: "Banks are diverging; investigate the drivers and treat signals cautiously.",
}


def classify(avg_corr: float, high: float, normal: float) -> str | None:
    """Regime name for one average-correlation value, or None if it can't be computed yet."""
    if avg_corr is None or (isinstance(avg_corr, float) and math.isnan(avg_corr)):
        return None
    if avg_corr > high:
        return HIGH
    if avg_corr >= normal:
        return NORMAL
    return LOW


def classify_series(avg_corr: pd.Series, regime_cfg: dict) -> pd.Series:
    hi = float(regime_cfg["high_correlation_threshold"])
    lo = float(regime_cfg["normal_correlation_threshold"])
    return avg_corr.map(lambda v: classify(v, hi, lo))
