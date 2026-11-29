import copy

import pandas as pd
import pytest
import yaml

from straits_gauge.config import DEFAULT_SETTINGS, ConfigError, load_settings, validate
from straits_gauge.main import check_ticker, run_check


@pytest.fixture
def raw():
    with DEFAULT_SETTINGS.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def test_default_settings_load():
    s = load_settings()
    assert s.tickers == ["D05.SI", "O39.SI", "U11.SI"]
    assert [x.short_name for x in s.universe] == ["DBS", "OCBC", "UOB"]
    assert s.path("cache_dir").name == "raw"


def test_weights_must_sum_to_one(raw):
    bad = copy.deepcopy(raw)
    bad["backtest"]["strong_weight"] = 0.50
    with pytest.raises(ConfigError, match="add up to 1.0"):
        validate(bad)


def test_regime_thresholds_order(raw):
    bad = copy.deepcopy(raw)
    bad["regime"]["normal_correlation_threshold"] = 0.90
    with pytest.raises(ConfigError, match="regime thresholds"):
        validate(bad)


def test_short_window_below_long(raw):
    bad = copy.deepcopy(raw)
    bad["metrics"]["short_window"] = 60
    with pytest.raises(ConfigError, match="short_window"):
        validate(bad)


def test_duplicate_tickers(raw):
    bad = copy.deepcopy(raw)
    bad["universe"][1]["ticker"] = "D05.SI"
    with pytest.raises(ConfigError, match="duplicate"):
        validate(bad)


def _fake_prices():
    idx = pd.bdate_range("2026-11-02", periods=20)
    return pd.DataFrame(
        {"Open": 40.0, "High": 41.0, "Low": 39.0, "Close": 40.5, "Adj Close": 40.5, "Volume": 1_000_000},
        index=idx,
    )


def test_check_ticker_ok():
    r = check_ticker("D05.SI", lambda t: (_fake_prices(), "SGD"))
    assert r.ok and r.rows == 20 and r.has_adj_close and r.currency == "SGD"


def test_check_ticker_empty_fails():
    r = check_ticker("XXX.SI", lambda t: (pd.DataFrame(), "?"))
    assert not r.ok and "no rows" in r.error


def test_check_ticker_network_error_fails():
    def boom(t):
        raise ConnectionError("blocked")

    r = check_ticker("D05.SI", boom)
    assert not r.ok and "ConnectionError" in r.error


def test_run_check_passes_with_fake_data(capsys):
    code = run_check(fetch=lambda t: (_fake_prices(), "SGD"))
    out = capsys.readouterr().out
    assert code == 0
    assert "D05.SI (DBS)" in out and "U11.SI (UOB)" in out
