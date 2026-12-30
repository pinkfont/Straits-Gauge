import json

import pandas as pd
import pytest

from conftest import NOW
from straits_gauge import alerts
from straits_gauge.data_loader import build_processed, normalize
from straits_gauge.indicators import compute
from straits_gauge.signals import build_gauge, label_history

NEXT_DAY = pd.Timestamp("2026-11-29 10:00", tz="Asia/Singapore")


class Inbox:
    """Fake Telegram: collects texts, can be told to fail."""

    def __init__(self):
        self.texts = []
        self.fail = False

    def __call__(self, text):
        if self.fail:
            raise RuntimeError("network down")
        self.texts.append(text)


def kinds(msgs):
    return [m.kind for m in msgs]


def test_first_run_sends_daily_report(settings, yahoo):
    inbox = Inbox()
    res = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert "daily" in kinds(res.sent)
    assert any(t.startswith("STRAITS GAUGE - 27 Nov 2026") for t in inbox.texts)
    assert all("not investment advice" in t for t in inbox.texts)


def test_second_run_same_day_sends_nothing(settings, yahoo):
    inbox = Inbox()
    alerts.run_daily(settings, inbox, yahoo, now=NOW)
    n = len(inbox.texts)
    res = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert res.sent == [] and len(inbox.texts) == n
    assert res.skipped_duplicates >= 1


def test_weekend_run_does_not_resend_fridays_report(settings, yahoo):
    inbox = Inbox()
    alerts.run_daily(settings, inbox, yahoo, now=NOW)
    res = alerts.run_daily(settings, inbox, yahoo, now=NEXT_DAY)
    assert "daily" not in kinds(res.sent)


def test_every_message_is_logged(settings, yahoo):
    inbox = Inbox()
    alerts.run_daily(settings, inbox, yahoo, now=NOW)
    lines = alerts.sent_log_path(settings).read_text(encoding="utf-8").splitlines()
    recs = [json.loads(x) for x in lines]
    assert len(recs) == len(inbox.texts)
    assert all(r["ok"] and r["text"] and r["time_sgt"] for r in recs)


def test_failed_send_is_retried_next_run(settings, yahoo):
    inbox = Inbox()
    inbox.fail = True
    res = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert res.failed and not res.sent
    inbox.fail = False
    res = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert "daily" in kinds(res.sent)


def test_dry_run_sends_and_logs_nothing(settings, yahoo):
    res = alerts.run_daily(settings, None, yahoo, now=NOW)
    assert "daily" in kinds(res.planned) and res.sent == []
    assert not alerts.sent_log_path(settings).exists()


def test_old_history_gap_alerts_once_only(settings, market, yahoo):
    gap = {t: df.drop(pd.Timestamp("2024-03-05", tz="Asia/Singapore")) for t, df in market.items()}
    yahoo.market = gap
    inbox = Inbox()
    res = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert "data" in kinds(res.sent)
    assert "2024-03-05" in next(m.text for m in res.sent if m.kind == "data")
    res = alerts.run_daily(settings, inbox, yahoo, now=NEXT_DAY)
    assert "data" not in kinds(res.sent)


def test_live_problem_alerts_once_per_day(settings, yahoo):
    inbox = Inbox()
    alerts.run_daily(settings, inbox, yahoo, now=NOW)
    yahoo.fail.add("D05.SI")  # download fails, cached data still used
    first = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    again = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    next_day = alerts.run_daily(settings, inbox, yahoo, now=NEXT_DAY)
    assert "data" in kinds(first.sent)
    assert "data" not in kinds(again.sent)
    assert "data" in kinds(next_day.sent)


def test_errors_send_data_problem_and_no_report(settings, yahoo):
    yahoo.fail.add("U11.SI")  # first download fails: no data for UOB at all
    inbox = Inbox()
    res = alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert kinds(res.sent) == ["data"]
    assert "DATA PROBLEM" in inbox.texts[0] and "No report was produced" in inbox.texts[0]
    assert "not investment advice" in inbox.texts[0]


def test_unfinished_day_is_not_alerted(settings, market, yahoo):
    monday = pd.Timestamp("2026-11-30", tz="Asia/Singapore")
    yahoo.market = {t: pd.concat([df, df.iloc[[-1]].set_axis([monday])]) for t, df in market.items()}
    res = alerts.run_daily(settings, Inbox(), yahoo, now="2026-11-30 14:00")
    assert "data" not in kinds(res.sent)


def test_switches_in_settings(settings, yahoo):
    settings.raw["telegram"]["daily_report"] = False
    res = alerts.run_daily(settings, Inbox(), yahoo, now=NOW)
    assert "daily" not in kinds(res.sent)


# ---- alert contents -------------------------------------------------------


@pytest.fixture
def ind(settings, market):
    frames = {t: normalize(df) for t, df in market.items()}
    return compute(*build_processed(frames, "adj_close")[:2], settings)


def test_ranking_alert_explains_change(ind, settings):
    hist = label_history(ind.rs).dropna()
    day = hist[hist != hist.shift()].index[5]
    msg = alerts.ranking_message(build_gauge(ind, settings, date=day))
    assert msg is not None and msg.kind == "ranking"
    assert "->" in msg.text and "score" in msg.text and "New ranking" in msg.text


def test_regime_alert_only_on_change(ind, settings):
    g = build_gauge(ind, settings)
    g.regime_changed = False
    assert alerts.regime_message(g) is None
    g.regime_changed, g.previous_regime, g.regime = True, "Normal differentiation", "High sector correlation"
    msg = alerts.regime_message(g)
    assert "Normal differentiation -> High sector correlation" in msg.text
    assert "less reliable" in msg.text


# ---- changes during missed days -------------------------------------------


def test_last_report_date_ignores_other_messages_and_same_day():
    sent = {"daily:2026-12-07", "daily:2026-12-11", "daily:2026-12-24", "regime:2026-12-23:x", "backtest:2026-W52"}
    assert alerts.last_report_date(sent, pd.Timestamp("2026-12-24")) == pd.Timestamp("2026-12-11")
    assert alerts.last_report_date(set(), pd.Timestamp("2026-12-24")) is None


def _gap_case(column):
    """(report day, day): nothing changed on the final day, but it did since the report day."""
    n = len(column)
    for i in range(100, n):
        if column.iloc[i] == column.iloc[i - 1] and column.iloc[i] != column.iloc[i - 4]:
            return column.index[i - 4], column.index[i]
    raise AssertionError("synthetic data has no such case")


def test_ranking_change_during_missed_days_is_alerted(ind, settings):
    last, day = _gap_case(label_history(ind.rs))
    assert alerts.ranking_message(build_gauge(ind, settings, date=day)) is None  # old behaviour: silent
    msg = alerts.ranking_message(build_gauge(ind, settings, date=day, since=last))
    assert msg is not None and f"Compared with: your last report ({last:%d %b %Y})" in msg.text


def test_regime_change_during_missed_days_is_alerted(ind, settings):
    last, day = ind.prices.index[-4], ind.prices.index[-1]
    ind.corr_short.loc[:last, "average"] = 0.70  # Normal on the day of the last report...
    ind.corr_short.loc[ind.prices.index[-3]:, "average"] = 0.90  # ...High from the next day on
    assert alerts.regime_message(build_gauge(ind, settings, date=day)) is None
    g = build_gauge(ind, settings, date=day, since=last)
    msg = alerts.regime_message(g)
    assert "Normal differentiation -> High sector correlation" in msg.text
    assert msg.keys == [f"regime:{g.date}:{g.regime}"]  # key format must never change


def test_no_missed_days_compares_with_last_close(ind, settings):
    days = ind.prices.index
    g = build_gauge(ind, settings, since=days[-2])
    assert g == build_gauge(ind, settings) and not g.days_skipped


def test_daily_job_uses_last_sent_report(settings, yahoo):
    old = "2026-11-10"
    msg = alerts.Message("daily", [f"daily:{old}"], "x")
    alerts.log_message(settings, msg, True, now=NOW)
    failed = alerts.Message("daily", ["daily:2026-11-20"], "x")
    alerts.log_message(settings, failed, False, "network down", now=NOW)
    inbox = Inbox()
    alerts.run_daily(settings, inbox, yahoo, now=NOW)
    changed = [t for t in inbox.texts if "ALERT" in t]
    assert changed and all("your last report (10 Nov 2026)" in t for t in changed)
    n = len(inbox.texts)
    alerts.run_daily(settings, inbox, yahoo, now=NOW)
    assert len(inbox.texts) == n  # still no duplicates
