"""Live paper-trading record: the backtest's rule, run forward with pretend money.

Each Saturday the weekly job writes down the rule's decision BEFORE its result
is known, then scores every earlier decision against holding one-third of each
bank. No real money, no broker.

What keeps it honest
--------------------
* The rule (weights, windows, costs) is copied into the first entry. Later
  changes to settings.yaml don't affect a record that has already started.
* A decision must be logged before noon on the day it trades. After that the
  week is marked "missed" and the old holdings stay; it is never filled in.
  (Noon, not 5pm, because SGX closes around midday on a few half-days.)
* Every entry carries a fingerprint (hash) of itself and of the entry before
  it, so an edited, removed or reordered line is detected.
* Only decisions are stored. Scores are recalculated from prices each time,
  because adjusted prices change whenever a dividend is paid.

Files (local only, never committed)
-----------------------------------
data/live_record/record.jsonl      the record; the only file that can't be recreated
data/live_record/scoreboard.csv    one row per week, rebuilt on every run
logs/live_record_head.json         how long the record should be, to notice if it goes missing

Research only, not investment advice.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from pathlib import Path

import pandas as pd

from straits_gauge import backtest, performance
from straits_gauge.alerts import Message
from straits_gauge.config import Settings
from straits_gauge.data_loader import _atomic_write
from straits_gauge.data_quality import SGT, holidays_known, latest_completed_session, to_sgt, trading_days
from straits_gauge.report import DISCLAIMER

CUTOFF_HOUR = 12  # Singapore time, on the day the decision trades


class RecordError(RuntimeError):
    """The record is missing, damaged or edited. Nothing is logged until it is restored."""


# --------------------------------------------------------------------------
# Reading, checking and writing the record
# --------------------------------------------------------------------------


def record_path(settings: Settings) -> Path:
    return settings.root / "data" / "live_record" / "record.jsonl"


def head_path(settings: Settings) -> Path:
    return settings.root / "logs" / "live_record_head.json"


def entry_hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse(path: Path) -> list[dict]:
    """Read a record file and check every line follows from the one before it."""
    try:
        entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    except ValueError:
        raise RecordError(f"{path.name} is damaged (a line can't be read)") from None
    if not entries:
        raise RecordError(f"{path.name} is empty")
    prev = ""
    for i, e in enumerate(entries, 1):
        ok = isinstance(e, dict) and e.get("n") == i and e.get("prev") == prev and e.get("hash") == entry_hash(e)
        if not ok or (e.get("type") == "start") != (i == 1):
            raise RecordError(f"{path.name} was edited or damaged at line {i}")
        prev = e["hash"]
    return entries


def load(settings: Settings) -> list[dict]:
    """The checked record, or [] if none was ever started. Raises RecordError if it's missing or altered."""
    path, head_file = record_path(settings), head_path(settings)
    try:
        head = json.loads(head_file.read_text(encoding="utf-8")) if head_file.exists() else None
        expected = (head["entries"], head["hash"]) if head else None
    except (ValueError, KeyError, TypeError):
        raise RecordError(f"{head_file.name} is damaged") from None
    if not path.exists():
        if expected:
            raise RecordError(f"the record is missing (it had {expected[0]} lines)")
        return []
    entries = parse(path)
    # The record may be one save ahead of the head file (a crash in between), never behind it
    if expected and (len(entries) < expected[0] or entries[expected[0] - 1]["hash"] != expected[1]):
        raise RecordError(f"the record is an older or different copy (expected {expected[0]} lines, found {len(entries)})")
    return entries


def save(settings: Settings, entries: list[dict]) -> None:
    text = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
    _atomic_write(record_path(settings), lambda p: p.write_bytes(text.encode("utf-8")))
    head = json.dumps({"entries": len(entries), "hash": entries[-1]["hash"]})
    _atomic_write(head_path(settings), lambda p: p.write_text(head, encoding="utf-8"))


def _append(entries: list[dict], **fields) -> None:
    e = {"n": len(entries) + 1, "prev": entries[-1]["hash"] if entries else "", **fields}
    e["hash"] = entry_hash(e)
    entries.append(e)


def restore(settings: Settings, backup: Path) -> tuple[int, int]:
    """Put a backup copy back. Returns (entries restored, entries the lost record had beyond it)."""
    copy = parse(Path(backup))
    try:
        current = load(settings)
    except RecordError:
        current = []
    if current:
        raise RecordError("the current record is healthy, so nothing was replaced")
    try:
        lost = max(0, json.loads(head_path(settings).read_text(encoding="utf-8"))["entries"] - len(copy))
    except (OSError, ValueError, KeyError, TypeError):
        lost = 0
    path = record_path(settings)
    if path.exists():  # keep the damaged file, in case something in it is still useful
        path.replace(path.with_name(f"damaged_{to_sgt():%Y%m%d_%H%M%S}.jsonl"))
    save(settings, copy)
    return len(copy), lost


# --------------------------------------------------------------------------
# The frozen rule
# --------------------------------------------------------------------------


def rule_from(settings: Settings) -> dict:
    b, m = settings.section("backtest"), settings.section("metrics")
    return {
        "tickers": settings.tickers,
        "rebalance_frequency": b.get("rebalance_frequency", "weekly"),
        "lookback_days": int(b.get("lookback_days", m["short_window"])),
        "volatility_days": int(b.get("volatility_days", m["volatility_window"])),
        "strong_weight": b["strong_weight"],
        "neutral_weight": b["neutral_weight"],
        "weak_weight": b["weak_weight"],
        "commission_bps": b["commission_bps"],
        "slippage_bps": b["slippage_bps"],
        "min_commission_sgd": b.get("min_commission_sgd", 0),
        "initial_capital": b.get("initial_capital", 100_000),
        "execution_price": "next_close",
    }


def with_rule(settings: Settings, rule: dict) -> Settings:
    """The settings, with the backtest section replaced by the record's frozen rule."""
    return replace(settings, raw={**settings.raw, "backtest": dict(rule)})


# --------------------------------------------------------------------------
# Logging decisions
# --------------------------------------------------------------------------


def trade_day(signal_date: pd.Timestamp, cal: str) -> pd.Timestamp:
    return trading_days(signal_date + pd.Timedelta(days=1), signal_date + pd.Timedelta(days=14), cal)[0]


def cutoff(trade_date) -> pd.Timestamp:
    return pd.Timestamp(trade_date).tz_localize(SGT) + pd.Timedelta(hours=CUTOFF_HOUR)


@dataclass
class Update:
    entries: list[dict]
    added: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def update(settings: Settings, prices: pd.DataFrame, returns: pd.DataFrame, now=None) -> Update:
    """Log the latest week's decision if it's still in time; mark weeks that were missed."""
    now = to_sgt(now)
    cal = settings.section("data").get("exchange_calendar", "XSES")
    entries = load(settings)
    result = Update(entries)
    rule = entries[0]["rule"] if entries else rule_from(settings)
    frozen = with_rule(settings, rule)

    latest = latest_completed_session(now, cal)
    first = pd.Timestamp(entries[-1]["signal_date"]) if entries else latest - pd.Timedelta(days=45)
    due = backtest.signal_dates(trading_days(first, latest, cal), cal, rule["rebalance_frequency"])
    due = [d for d in due if d > first] if entries else list(due[-1:])

    for d in due:
        trades_on = trade_day(d, cal)
        when = {"signal_date": f"{d:%Y-%m-%d}", "trade_date": f"{trades_on:%Y-%m-%d}",
                "logged_at_sgt": f"{now:%Y-%m-%d %H:%M:%S}"}
        if now >= cutoff(trades_on):
            if entries:  # a record can't begin with a missed week
                _append(entries, type="missed", **when)
                result.added.append(entries[-1])
            continue
        known = prices.loc[:d, rule["tickers"]]
        plan = backtest.plan_rebalances(known, returns.loc[:d, rule["tickers"]], frozen) if len(known) else []
        if not plan or plan[-1].signal_date != d:
            result.problems.append(
                f"This week's decision is NOT logged yet: no complete prices for {d:%d %b}. "
                f"Run scripts\\run_weekly.bat again before noon on {trades_on:%a %d %b}, or the week counts as missed."
            )
            continue
        if not entries:
            _append(entries, type="start", signal_date=when["signal_date"], started_at_sgt=when["logged_at_sgt"], rule=rule)
        r = plan[-1]
        _append(entries, type="decision", **when, labels=r.labels,
                weights={t: float(w) for t, w in r.weights.items()},
                prices={t: round(float(known.loc[d, t]), 6) for t in rule["tickers"]})
        result.added.append(entries[-1])

    if result.added:
        save(settings, entries)
    year = (now + pd.Timedelta(days=30)).year
    if not holidays_known(year, cal):
        result.problems.append(f"SGX holidays for {year} aren't in the calendar yet, so dates around holidays may be wrong. "
                               "Ask Claude to add them (EXTRA_HOLIDAYS in data_quality.py).")
    return result


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------


@dataclass
class Score:
    table: pd.DataFrame  # one row per week
    rule_return: float | None = None  # since the first trade, after costs
    hold_return: float | None = None
    as_of: pd.Timestamp | None = None


def score(settings: Settings, entries: list[dict], prices: pd.DataFrame) -> Score:
    """Value the rule and the equal-weight hold from the first trade to the latest close."""
    rule = entries[0]["rule"]
    prices = prices[rule["tickers"]]
    weeks = entries[1:]
    names = {s.ticker: s.short_name for s in settings.universe}

    def filled(e) -> pd.Timestamp | None:
        """The day it trades; if that day's price is missing, the next day that has one."""
        later = prices.index[prices.index >= pd.Timestamp(e["trade_date"])]
        return later[0] if len(later) else None

    days = [filled(e) for e in weeks]
    targets = {d: pd.Series(e["weights"]) for d, e in zip(days, weeks) if d is not None and e["type"] == "decision"}
    rows = [{"signal_date": e["signal_date"], "trade_date": e["trade_date"], "status": e["type"],
             "logged_at_sgt": e["logged_at_sgt"],
             **{f"{names.get(t, t)}_weight": e.get("weights", {}).get(t) for t in rule["tickers"]}} for e in weeks]
    if not targets:
        return Score(pd.DataFrame(rows))

    first = min(targets)
    start = prices.index[prices.index.get_loc(first) - 1]  # all cash at this close
    commission = float(rule["commission_bps"]) / 10_000
    rate = commission + float(rule["slippage_bps"]) / 10_000

    def equity(t):
        return backtest.simulate(prices, prices, t, start, float(rule["initial_capital"]), rate,
                                 float(rule["min_commission_sgd"]), commission).equity

    n = len(rule["tickers"])
    strat, hold = equity(targets), equity({first: pd.Series(1.0 / n, index=rule["tickers"])})
    end = prices.index[-1]
    prev = start
    for i, row in enumerate(rows):
        if days[i] is None:
            continue
        nxt = days[i + 1] if i + 1 < len(days) else None
        to = nxt if nxt is not None else end
        row |= {
            "scored_to": f"{to:%Y-%m-%d}",
            "rule_week": strat[to] / strat[prev] - 1,
            "hold_week": hold[to] / hold[prev] - 1,
            "rule_total": strat[to] / strat[start] - 1,
            "hold_total": hold[to] / hold[start] - 1,
        }
        row["gap_total"] = row["rule_total"] - row["hold_total"]
        prev = to
    return Score(pd.DataFrame(rows), strat[end] / strat[start] - 1, hold[end] / hold[start] - 1, end)


def save_scoreboard(settings: Settings, s: Score) -> Path:
    path = record_path(settings).with_name("scoreboard.csv")
    _atomic_write(path, lambda p: s.table.to_csv(p, index=False, float_format="%.6f"))
    return path


# --------------------------------------------------------------------------
# Telegram text and backup
# --------------------------------------------------------------------------


def summary_text(settings: Settings, entries: list[dict], s: Score) -> str:
    names = {x.ticker: x.short_name for x in settings.universe}
    last, weeks = entries[-1], entries[1:]
    missed = sum(e["type"] == "missed" for e in weeks)
    trade = f"{pd.Timestamp(last['trade_date']):%a %d %b}"
    lines = [f"LIVE PAPER RECORD - week {len(weeks)}" + (f" ({missed} missed)" if missed else "")]
    if last["type"] == "decision":
        order = sorted(last["weights"], key=lambda t: -last["weights"][t])
        lines.append(f"Decision for {trade}: " + ", ".join(f"{names.get(t, t)} {last['weights'][t] * 100:.0f}%" for t in order))
    else:
        lines.append(f"Decision for {trade}: MISSED (not logged in time), old holdings stay")
    if s.as_of is None:
        lines.append("Score: starts after the first trade")
    else:
        p = performance.p
        lines.append(f"Score to {s.as_of:%d %b}, after costs: rule {p(s.rule_return)}, equal hold {p(s.hold_return)} "
                     f"(gap {p(s.rule_return - s.hold_return)})")
    return "\n".join(lines)


def backup_message(entries: list[dict], summary: str) -> Message:
    """The caption sent with the record file; its key changes whenever the record does."""
    text = f"{summary}\n\nBackup file attached. Keep this chat: it's the only other copy.\n{DISCLAIMER}"
    return Message("live_record", [f"live_record:{len(entries)}:{entries[-1]['hash'][:12]}"], text)


def problem_message(problems: list[str], now=None) -> Message:
    today = f"{to_sgt(now):%Y-%m-%d}"
    digest = hashlib.sha256("\n".join(problems).encode("utf-8")).hexdigest()[:8]
    text = "\n".join(["STRAITS GAUGE - LIVE RECORD PROBLEM", ""] + [f"- {x}" for x in problems] + ["", DISCLAIMER])
    return Message("live_record_problem", [f"live_problem:{today}:{digest}"], text)
