"""Load and check settings.yaml and the .env secrets file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS = PROJECT_ROOT / "config" / "settings.yaml"
DEFAULT_ENV = PROJECT_ROOT / ".env"


class ConfigError(ValueError):
    """Raised when settings.yaml has a missing or impossible value."""


@dataclass(frozen=True)
class Stock:
    ticker: str
    name: str
    short_name: str


@dataclass(frozen=True)
class Settings:
    raw: dict[str, Any]
    universe: list[Stock]
    root: Path

    def section(self, name: str) -> dict[str, Any]:
        return self.raw[name]

    def path(self, key: str) -> Path:
        """Absolute path for a folder named in the data section, e.g. 'cache_dir'."""
        return self.root / self.raw["data"][key]

    @property
    def tickers(self) -> list[str]:
        return [s.ticker for s in self.universe]


REQUIRED_SECTIONS = ["universe", "data", "metrics", "regime", "backtest", "telegram"]


def load_settings(path: Path | str = DEFAULT_SETTINGS) -> Settings:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"Settings file not found: {path}")
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    validate(raw)
    universe = [
        Stock(
            ticker=item["ticker"],
            name=item["name"],
            short_name=item.get("short_name", item["ticker"]),
        )
        for item in raw["universe"]
    ]
    root = path.parent.parent
    return Settings(raw=raw, universe=universe, root=root)


def validate(raw: dict[str, Any]) -> None:
    missing = [s for s in REQUIRED_SECTIONS if s not in raw]
    if missing:
        raise ConfigError(f"settings.yaml is missing section(s): {', '.join(missing)}")

    universe = raw["universe"]
    if not isinstance(universe, list) or len(universe) < 2:
        raise ConfigError("universe must list at least two stocks")
    tickers = [u.get("ticker") for u in universe]
    if any(not t for t in tickers):
        raise ConfigError("every universe entry needs a ticker")
    if len(set(tickers)) != len(tickers):
        raise ConfigError("universe has duplicate tickers")

    m = raw["metrics"]
    for key in ("short_window", "long_window", "volatility_window", "annualization_factor"):
        if not isinstance(m.get(key), int) or m[key] <= 1:
            raise ConfigError(f"metrics.{key} must be a whole number above 1")
    if m["short_window"] >= m["long_window"]:
        raise ConfigError("metrics.short_window must be smaller than metrics.long_window")

    r = raw["regime"]
    hi, lo = r.get("high_correlation_threshold"), r.get("normal_correlation_threshold")
    if not (isinstance(hi, (int, float)) and isinstance(lo, (int, float)) and -1 <= lo < hi <= 1):
        raise ConfigError("regime thresholds must satisfy -1 <= normal < high <= 1")

    sig = raw.get("signal", {}) or {}
    if "stable_days_for_medium" in sig and (
        not isinstance(sig["stable_days_for_medium"], int) or sig["stable_days_for_medium"] < 1
    ):
        raise ConfigError("signal.stable_days_for_medium must be a whole number of at least 1")

    b = raw["backtest"]
    weights = [b.get("strong_weight"), b.get("neutral_weight"), b.get("weak_weight")]
    if any(not isinstance(w, (int, float)) or w < 0 for w in weights):
        raise ConfigError("backtest weights must be non-negative numbers")
    if abs(sum(weights) - 1.0) > 1e-9:
        raise ConfigError(f"backtest weights must add up to 1.0 (they add up to {sum(weights):.4f})")
    if not (weights[0] >= weights[1] >= weights[2]):
        raise ConfigError("backtest weights must go strong >= neutral >= weak")
    for key in ("commission_bps", "slippage_bps", "min_commission_sgd"):
        if not isinstance(b.get(key), (int, float)) or b[key] < 0:
            raise ConfigError(f"backtest.{key} must be zero or more")
    if b.get("rebalance_frequency", "weekly") not in ("weekly", "monthly"):
        raise ConfigError("backtest.rebalance_frequency must be 'weekly' or 'monthly'")
    if b.get("execution_price") not in ("next_close", "next_open"):
        raise ConfigError("backtest.execution_price must be 'next_close' or 'next_open'")


def load_secrets(env_path: Path | str = DEFAULT_ENV) -> dict[str, str | None]:
    """Read Telegram secrets from .env (if present) or the environment.

    Placeholder values copied from .env.example count as missing.
    """
    from dotenv import load_dotenv

    load_dotenv(env_path, override=False)
    secrets = {}
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        value = os.getenv(key)
        if value and value.startswith("your_"):
            value = None
        secrets[key] = value
    return secrets
