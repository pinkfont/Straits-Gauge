"""Milestone 4: which Telegram messages to send, without duplicates.

The daily job (`python -m straits_gauge.main run`) does:

    update data -> build gauge -> decide messages -> drop ones already sent -> send -> log

Message types
-------------
daily    the full gauge report, once per data date
regime   the 20-day correlation regime changed since the last daily report sent
ranking  a bank moved between Strong / Neutral / Weak since then
data     missing, stale or invalid data

Comparing with the last report sent (normally the previous trading day) means a
change that happened while the laptop was off still triggers an alert.

Duplicates
----------
Every message has a key. A key that was already sent successfully is never
sent again. Keys are built so that:

* the daily report, regime and ranking alerts go out once per data date, so
  running the job twice (e.g. a 6:30pm run and an 8:30pm catch-up) is harmless;
* "live" data problems (stale data, failed downloads, errors) are re-sent at
  most once per calendar day while they last;
* problems found in OLD history (e.g. one missing day in 2024) are sent once
  and then stay quiet, so a single old gap doesn't alert you every day.

Every message, sent or failed, is appended to logs/telegram_sent.jsonl.
Failed sends are not marked as sent, so the next run tries again.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pandas as pd

from straits_gauge import data_loader, indicators, signals
from straits_gauge.config import Settings
from straits_gauge.data_quality import ERROR, Issue, to_sgt
from straits_gauge.report import DISCLAIMER, format_gauge, num, pct, since_text
from straits_gauge.regime import INTERPRETATION

# Problems about the data RIGHT NOW: alert at most once per day while they last.
LIVE_CHECKS = {"stale", "not_current", "download", "no_cache", "empty", "too_short"}
# Normal and expected; never alerted.
SILENT_CHECKS = {"unfinished_day"}


@dataclass
class Message:
    kind: str  # daily | regime | ranking | data | test
    keys: list[str]  # dedup keys this message covers
    text: str


# --------------------------------------------------------------------------
# Building messages
# --------------------------------------------------------------------------


def daily_message(g: signals.Gauge) -> Message:
    return Message("daily", [f"daily:{g.date}"], format_gauge(g))


def regime_message(g: signals.Gauge) -> Message | None:
    if not g.regime_changed:
        return None
    text = "\n".join(
        [
            f"STRAITS GAUGE ALERT - regime change ({pd.Timestamp(g.date):%d %b %Y})",
            "",
            f"{g.previous_regime} -> {g.regime}",
            f"Compared with: {since_text(g)}",
            f"Average {g.short_window}d correlation: {num(g.avg_corr_short)}",
            INTERPRETATION.get(g.regime, ""),
            "",
            f"Data as of: {g.date} close",
            DISCLAIMER,
        ]
    )
    return Message("regime", [f"regime:{g.date}:{g.regime}"], text)


def ranking_message(g: signals.Gauge) -> Message | None:
    if not g.ranking_changed or not g.previous_labels:
        return None
    moved = [f"{b.name}: {g.previous_labels.get(b.ticker)} -> {b.label}" for b in g.banks
             if g.previous_labels.get(b.ticker) != b.label]
    order = sorted(g.banks, key=lambda b: -b.rs)
    why = [
        f"{b.label} {b.name}: score {num(b.rs)} ({g.short_window}d return {pct(b.returns.get(g.short_window, float('nan')))}"
        f" / volatility {pct(b.volatility).lstrip('+')})"
        for b in order
    ]
    text = "\n".join(
        [f"STRAITS GAUGE ALERT - ranking change ({pd.Timestamp(g.date):%d %b %Y})", ""]
        + moved
        + [f"Compared with: {since_text(g)}"]
        + ["", "New ranking (relative strength = return / volatility):"]
        + why
        + ["", f"Data as of: {g.date} close", DISCLAIMER]
    )
    ranking_key = ">".join(b.ticker for b in order)
    return Message("ranking", [f"ranking:{g.date}:{ranking_key}"], text)


def issue_key(issue: Issue, today: str) -> str | None:
    if issue.check in SILENT_CHECKS:
        return None
    if issue.level == ERROR or issue.check in LIVE_CHECKS:
        return f"data:{today}:{issue.ticker}:{issue.check}"
    return f"data:history:{issue.ticker}:{issue.check}:{issue.message}"


def data_message(issues: list[Issue], sent: set[str], now, data_date: str) -> Message | None:
    today = f"{to_sgt(now):%Y-%m-%d}"
    new = []
    for i in issues:
        k = issue_key(i, today)
        if k and k not in sent:
            new.append((k, i))
    if not new:
        return None
    errors = any(i.level == ERROR for _, i in new)
    lines = [
        f"STRAITS GAUGE - DATA {'PROBLEM' if errors else 'WARNING'} ({to_sgt(now):%d %b %Y %H:%M} SGT)",
        "",
    ]
    lines += [f"- {i}" for _, i in new]
    if errors:
        lines += ["", "No report was produced from this data. The previous saved data is unchanged."]
    lines += ["", f"Latest good data: {data_date or 'none yet'}", DISCLAIMER]
    return Message("data", [k for k, _ in new], "\n".join(lines))


# --------------------------------------------------------------------------
# Sent log (also the duplicate check)
# --------------------------------------------------------------------------


def sent_log_path(settings: Settings) -> Path:
    return settings.root / "logs" / "telegram_sent.jsonl"


def already_sent(settings: Settings) -> set[str]:
    path = sent_log_path(settings)
    keys: set[str] = set()
    if not path.exists():
        return keys
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("ok"):
            keys.update(rec.get("keys", []))
    return keys


def last_report_date(sent: set[str], before: pd.Timestamp) -> pd.Timestamp | None:
    """Data date of the latest daily report sent for a day before `before`, if any."""
    dates = [pd.Timestamp(k.removeprefix("daily:")) for k in sent if k.startswith("daily:")]
    return max((d for d in dates if d < before), default=None)


def log_message(settings: Settings, msg: Message, ok: bool, error: str = "", now=None) -> None:
    path = sent_log_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "time_sgt": f"{to_sgt(now):%Y-%m-%d %H:%M:%S}",
        "kind": msg.kind,
        "ok": ok,
        "error": error,
        "keys": msg.keys,
        "text": msg.text,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def backtest_message(text: str, data_date: pd.Timestamp) -> Message:
    """One backtest summary per week of data (so a re-run on Sunday doesn't repeat it)."""
    year, week, _ = pd.Timestamp(data_date).isocalendar()
    return Message("backtest", [f"backtest:{year}-W{week:02d}"], text)


# --------------------------------------------------------------------------
# The daily job
# --------------------------------------------------------------------------


Sender = Callable[[str], None]  # takes the text, raises on failure


@dataclass
class RunResult:
    pipeline: data_loader.PipelineResult
    planned: list[Message] = field(default_factory=list)
    skipped_duplicates: int = 0
    sent: list[Message] = field(default_factory=list)
    failed: list[tuple[Message, str]] = field(default_factory=list)


def plan_messages(settings: Settings, pipeline: data_loader.PipelineResult, now=None) -> tuple[list[Message], int]:
    """Every message this run should send, minus those already sent. Returns (messages, duplicates_skipped)."""
    tcfg = settings.section("telegram")
    sent = already_sent(settings)
    candidates: list[Message] = []

    data_date = pipeline.last_date
    if pipeline.ok:
        prices, returns, meta = data_loader.load_processed(settings)
        g = signals.build_gauge(indicators.compute(prices, returns, settings), settings, meta=meta,
                                since=last_report_date(sent, prices.index[-1]))
        data_date = g.date
        if tcfg.get("regime_alerts", True):
            candidates.append(regime_message(g))
        if tcfg.get("ranking_alerts", True):
            candidates.append(ranking_message(g))
        if tcfg.get("daily_report", True):
            candidates.append(daily_message(g))
    else:
        try:
            _, _, meta = data_loader.load_processed(settings)
            data_date = meta.get("data_as_of", "")
        except FileNotFoundError:
            data_date = ""

    if tcfg.get("data_alerts", True):
        # Data message goes first so you know about problems before reading the report
        candidates.insert(0, data_message(pipeline.report.issues, sent, now, data_date))

    planned, dupes = [], 0
    for m in candidates:
        if m is None:
            continue
        if all(k in sent for k in m.keys):
            dupes += 1
            continue
        planned.append(m)
    return planned, dupes


def run_daily(
    settings: Settings,
    send: Sender | None,
    fetch=data_loader.yahoo_fetch,
    now=None,
) -> RunResult:
    """Update data, then send whatever is new. `send=None` means dry run (nothing sent or logged)."""
    pipeline = data_loader.run_update(settings, fetch, now=now)
    planned, dupes = plan_messages(settings, pipeline, now)
    result = RunResult(pipeline, planned, dupes)
    if send is None:
        return result
    for m in planned:
        try:
            send(m.text)
        except Exception as exc:
            result.failed.append((m, str(exc)))
            log_message(settings, m, False, str(exc), now)
        else:
            result.sent.append(m)
            log_message(settings, m, True, now=now)
    return result
