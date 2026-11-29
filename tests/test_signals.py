import pandas as pd
import pytest

from conftest import make_market
from straits_gauge import regime as rg
from straits_gauge.data_loader import build_processed, normalize
from straits_gauge.indicators import compute
from straits_gauge.report import format_gauge
from straits_gauge.signals import build_gauge, label_history, make_signal, rank_labels, stable_days

NAMES = {"D05.SI": "DBS", "O39.SI": "OCBC", "U11.SI": "UOB"}


# ---- regime ---------------------------------------------------------------


@pytest.mark.parametrize(
    "corr, expected",
    [(0.95, rg.HIGH), (0.851, rg.HIGH), (0.85, rg.NORMAL), (0.70, rg.NORMAL), (0.60, rg.NORMAL),
     (0.599, rg.LOW), (-0.2, rg.LOW), (float("nan"), None)],
)
def test_regime_boundaries(corr, expected):
    assert rg.classify(corr, 0.85, 0.60) == expected


# ---- ranking --------------------------------------------------------------


def test_rank_labels():
    row = pd.Series({"D05.SI": 0.4, "O39.SI": -0.1, "U11.SI": 0.1})
    assert rank_labels(row) == {"D05.SI": "Strong", "O39.SI": "Weak", "U11.SI": "Neutral"}


def test_rank_labels_blank_when_any_missing():
    assert rank_labels(pd.Series({"D05.SI": 0.4, "O39.SI": float("nan"), "U11.SI": 0.1})) is None


def test_stable_days_counts_unchanged_ranking():
    idx = pd.bdate_range("2026-01-05", periods=6)
    rs = pd.DataFrame(
        {"A": [1, 1, 3, 3, 3, 3], "B": [2, 2, 2, 2, 2, 2], "C": [3, 3, 1, 1, 1, 1]}, index=idx, dtype=float
    )
    hist = label_history(rs)
    assert stable_days(hist, idx[-1]) == 4
    assert stable_days(hist, idx[1]) == 2


# ---- signal ---------------------------------------------------------------

LABELS = {"D05.SI": "Strong", "O39.SI": "Neutral", "U11.SI": "Weak"}


def test_medium_needs_normal_regime_on_both_windows_and_stable_ranking():
    s = make_signal(LABELS, NAMES, rg.NORMAL, rg.NORMAL, 5, 5)
    assert s.confidence == "Medium"
    assert s.text == "Moderate DBS overweight / UOB underweight"


@pytest.mark.parametrize(
    "short, long_, days",
    [(rg.HIGH, rg.HIGH, 20), (rg.LOW, rg.LOW, 20), (rg.NORMAL, rg.HIGH, 20), (rg.NORMAL, rg.NORMAL, 4)],
)
def test_otherwise_low(short, long_, days):
    s = make_signal(LABELS, NAMES, short, long_, days, 5)
    assert s.confidence == "Low"
    assert s.text.startswith("Mild DBS overweight")
    assert s.reasons


def test_no_signal_without_data():
    assert make_signal(None, NAMES, None, None, 0, 5).confidence == "None"


# ---- full gauge -----------------------------------------------------------


@pytest.fixture
def ind(settings):
    frames = {t: normalize(df) for t, df in make_market().items()}
    prices, returns, _ = build_processed(frames, "adj_close")
    return compute(prices, returns, settings)


def test_gauge_latest_day(ind, settings):
    g = build_gauge(ind, settings, meta={"price_field": "adj_close", "warnings": []})
    assert g.date == "2026-11-27"
    assert [b.name for b in g.banks] == ["DBS", "OCBC", "UOB"]
    assert sorted(b.label for b in g.banks) == ["Neutral", "Strong", "Weak"]
    assert set(g.corr_short) == {"DBS-OCBC", "DBS-UOB", "OCBC-UOB"}
    assert g.regime == rg.classify(g.avg_corr_short, 0.85, 0.60)
    assert g.avg_corr_short == pytest.approx(sum(g.corr_short.values()) / 3)


def test_gauge_weekend_date_uses_friday(ind, settings):
    assert build_gauge(ind, settings, date="2026-11-29").date == "2026-11-27"


def test_gauge_too_early_has_no_signal(ind, settings):
    g = build_gauge(ind, settings, date=ind.prices.index[10])
    assert g.signal.confidence == "None"
    assert "n/a" in format_gauge(g)


def test_gauge_detects_ranking_change(ind, settings):
    hist = label_history(ind.rs).dropna()
    changed = hist[hist != hist.shift()].index[5]  # a day the ranking flipped
    g = build_gauge(ind, settings, date=changed)
    assert g.ranking_changed and g.days_stable == 1
    assert "Changes since last close" in format_gauge(g)


def test_report_text(ind, settings):
    g = build_gauge(ind, settings, meta={"warnings": ["[WARN] something"]})
    text = format_gauge(g)
    assert text.startswith("STRAITS GAUGE - 27 Nov 2026")
    for must in ["DBS (D05.SI)", "OCBC (O39.SI)", "UOB (U11.SI)", "20d return:", "20d volatility:",
                 "Relative strength:", "60d beta:", "Average 20d correlation:", "Regime:", "Signal:",
                 "Confidence:", "Data as of: 2026-11-27 close", "Data warnings: 1",
                 "Research signal only, not investment advice."]:
        assert must in text
