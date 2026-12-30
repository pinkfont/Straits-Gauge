"""The live paper record: on time, never edited, never filled in afterwards, recoverable."""

import json

import pandas as pd
import pytest

from conftest import make_market
from straits_gauge import live_record as lr
from straits_gauge import telegram
from straits_gauge.data_loader import build_processed, normalize
from straits_gauge.data_quality import holidays_known, latest_completed_session, trading_days
from straits_gauge.main import run_live, update_live_record


@pytest.fixture(scope="module")
def data():
    frames = {t: normalize(df) for t, df in make_market(start="2026-06-01", end="2027-02-05").items()}
    prices, returns, _ = build_processed(frames, "adj_close")
    return prices, returns


def at(text):
    return pd.Timestamp(text, tz="Asia/Singapore")


def run(settings, data, now, upto=None):
    """One weekly job at `now`, seeing only prices already published by then."""
    cut = pd.Timestamp(upto) if upto else latest_completed_session(at(now))
    return lr.update(settings, data[0].loc[:cut], data[1].loc[:cut], at(now))


def kinds(entries):
    return [(e["type"], e.get("signal_date")) for e in entries]


# ---- calendar ------------------------------------------------------------


def test_2027_holidays_are_not_trading_days():
    assert list(trading_days("2026-12-31", "2027-01-05").strftime("%d %b")) == ["31 Dec", "04 Jan", "05 Jan"]
    assert latest_completed_session(at("2027-01-02 10:00")) == pd.Timestamp("2026-12-31")
    assert holidays_known(2026) and holidays_known(2027) and not holidays_known(2030)


# ---- logging -------------------------------------------------------------


def test_first_decision_over_new_year(settings, data):
    u = run(settings, data, "2027-01-02 10:00")
    assert u.problems == []
    assert kinds(u.entries) == [("start", "2026-12-31"), ("decision", "2026-12-31")]
    d = u.entries[1]
    assert d["trade_date"] == "2027-01-04"
    assert sorted(d["weights"].values()) == [0.25, 0.30, 0.45]
    assert lr.load(settings) == u.entries


def test_running_twice_logs_once(settings, data):
    run(settings, data, "2027-01-02 10:00")
    u = run(settings, data, "2027-01-02 15:00")
    assert u.added == [] and len(u.entries) == 2


@pytest.mark.parametrize("now, logged", [("2027-01-04 11:59", True), ("2027-01-04 12:00", False)])
def test_late_decision_is_refused(settings, data, now, logged):
    assert bool(run(settings, data, now).entries) == logged


def test_missed_weeks_are_marked_not_filled_in(settings, data):
    run(settings, data, "2027-01-02 10:00")
    u = run(settings, data, "2027-01-23 10:00")
    assert kinds(u.added) == [("missed", "2027-01-08"), ("missed", "2027-01-15"), ("decision", "2027-01-22")]
    assert "weights" not in u.added[0]


def test_midweek_run_logs_nothing_new(settings, data):
    run(settings, data, "2027-01-02 10:00")
    assert run(settings, data, "2027-01-06 20:00").added == []


def test_no_decision_from_stale_prices(settings, data):
    u = run(settings, data, "2027-01-02 10:00", upto="2026-12-30")
    assert u.entries == [] and "NOT logged" in u.problems[0]
    assert not lr.record_path(settings).exists()


def test_rule_is_frozen_when_the_record_starts(settings, data):
    run(settings, data, "2027-01-02 10:00")
    settings.section("backtest")["strong_weight"] = 0.90
    settings.section("backtest")["weak_weight"] = 0.05
    settings.section("backtest")["neutral_weight"] = 0.05
    assert sorted(run(settings, data, "2027-01-09 10:00").entries[-1]["weights"].values()) == [0.25, 0.30, 0.45]


def test_unknown_holiday_year_is_flagged(settings, data):
    assert "2028" in run(settings, data, "2027-12-11 10:00", upto="2027-02-05").problems[-1]


# ---- scoring -------------------------------------------------------------


def test_score_matches_hand_calculation(settings, data):
    run(settings, data, "2027-01-02 10:00")
    entries = run(settings, data, "2027-01-09 10:00").entries
    px = data[0].loc[:"2027-01-08"]
    s = lr.score(settings, entries, px)
    growth = px.loc["2027-01-08"] / px.loc["2027-01-04"]
    paid = 1 - 0.0015  # 0.15% on the money invested (sized so costs come out of the portfolio)
    w = pd.Series(entries[1]["weights"])
    assert s.rule_return == pytest.approx((w * growth).sum() * paid - 1, abs=1e-5)
    assert s.hold_return == pytest.approx(growth.mean() * paid - 1, abs=1e-5)


def test_missed_week_keeps_old_holdings(settings, data):
    run(settings, data, "2027-01-02 10:00")
    entries = run(settings, data, "2027-01-16 10:00").entries  # 8 Jan missed
    px = data[0].loc[:"2027-01-15"]
    s = lr.score(settings, entries, px)
    growth = px.loc["2027-01-15"] / px.loc["2027-01-04"]
    assert s.rule_return == pytest.approx((pd.Series(entries[1]["weights"]) * growth).sum() * 0.9985 - 1, abs=1e-5)


def test_weekly_rows_multiply_up_to_the_total(settings, data):
    for day in ("02", "09", "16", "23", "30"):
        entries = run(settings, data, f"2027-01-{day} 10:00").entries
    s = lr.score(settings, entries, data[0].loc[:"2027-02-04"])
    assert len(s.table) == 5
    assert (1 + s.table["rule_week"]).prod() - 1 == pytest.approx(s.rule_return)
    assert (1 + s.table["hold_week"]).prod() - 1 == pytest.approx(s.hold_return)


def test_dividend_readjustment_does_not_change_scores(settings, data):
    run(settings, data, "2027-01-02 10:00")
    entries = run(settings, data, "2027-01-09 10:00").entries
    px = data[0].loc[:"2027-01-08"]
    assert lr.score(settings, entries, px * 0.97).rule_return == pytest.approx(lr.score(settings, entries, px).rule_return)


# ---- tampering and loss --------------------------------------------------


@pytest.fixture
def record(settings, data):
    run(settings, data, "2027-01-02 10:00")
    run(settings, data, "2027-01-09 10:00")
    return lr.record_path(settings)


def test_edited_entry_is_detected(settings, record):
    lines = record.read_text(encoding="utf-8").splitlines()
    e = json.loads(lines[1])
    e["weights"]["D05.SI"] = 0.99
    lines[1] = json.dumps(e)
    record.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(lr.RecordError, match="line 2"):
        lr.load(settings)


@pytest.mark.parametrize("keep", [slice(0, 2), slice(1, 3)])
def test_removed_lines_are_detected(settings, record, keep):
    lines = record.read_text(encoding="utf-8").splitlines()[keep]
    record.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(lr.RecordError):
        lr.load(settings)


def test_missing_record_stops_logging(settings, data, record):
    record.unlink()
    with pytest.raises(lr.RecordError, match="missing"):
        run(settings, data, "2027-01-16 10:00")
    assert not record.exists()  # no new record started from zero


def test_restore_then_carry_on(settings, data, record, tmp_path):
    copy = tmp_path / "live_record_2027-01-08.jsonl"
    copy.write_bytes(record.read_bytes())
    record.unlink()
    assert lr.restore(settings, copy) == (3, 0)
    assert kinds(run(settings, data, "2027-01-16 10:00").added) == [("decision", "2027-01-15")]


def test_restoring_an_older_copy_marks_the_gap_missed(settings, data, record, tmp_path):
    copy = tmp_path / "old.jsonl"
    copy.write_text("".join(record.read_text(encoding="utf-8").splitlines(True)[:2]), encoding="utf-8")
    record.unlink()
    assert lr.restore(settings, copy) == (2, 1)
    added = run(settings, data, "2027-01-16 10:00").added
    assert kinds(added) == [("missed", "2027-01-08"), ("decision", "2027-01-15")]


def test_restore_never_replaces_a_healthy_record(settings, record, tmp_path):
    copy = tmp_path / "copy.jsonl"
    copy.write_bytes(record.read_bytes())
    with pytest.raises(lr.RecordError, match="healthy"):
        lr.restore(settings, copy)


# ---- weekly job and Telegram ---------------------------------------------


class Outbox:
    def __init__(self):
        self.texts, self.files, self.down = [], [], False

    def text(self, text):
        self.texts.append(text)

    def file(self, name, content, caption):
        if self.down:
            raise telegram.TelegramError("could not reach Telegram")
        self.files.append((name, content, caption))


def job(settings, data, box, now):
    cut = latest_completed_session(at(now))
    return update_live_record(settings, data[0].loc[:cut], data[1].loc[:cut], box.text, box.file, at(now))


def test_backup_file_is_the_record_and_goes_once(settings, data):
    box = Outbox()
    text, ok = job(settings, data, box, "2027-01-02 10:00")
    assert ok and "Decision for Mon 04 Jan" in text and "starts after the first trade" in text
    job(settings, data, box, "2027-01-02 11:00")
    assert len(box.files) == 1 and box.texts == []
    name, content, caption = box.files[0]
    assert name == "live_record_2026-12-31.jsonl"
    assert content == lr.record_path(settings).read_bytes()
    assert text in caption and "not investment advice" in caption and len(caption) <= 1024


def test_failed_backup_keeps_the_decision_and_retries(settings, data):
    box = Outbox()
    box.down = True
    assert job(settings, data, box, "2027-01-02 10:00")[1] is False
    assert len(lr.load(settings)) == 2
    box.down = False
    assert job(settings, data, box, "2027-01-02 11:00")[1] is True
    assert len(box.files) == 1


def test_missing_record_sends_one_alert(settings, data, record):
    record.unlink()
    box = Outbox()
    for hour in (10, 11):
        assert job(settings, data, box, f"2027-01-16 {hour}:00") == ("", False)
    assert len(box.texts) == 1 and "missing" in box.texts[0] and "--restore" in box.texts[0]
    assert box.files == []


def test_live_command_on_missing_and_restored_record(settings, data, record, tmp_path, capsys):
    (settings.root / "data" / "processed").mkdir(parents=True)
    data[0].loc[:"2027-01-08"].to_parquet(settings.path("processed_dir") / "prices.parquet")
    data[1].to_parquet(settings.path("processed_dir") / "returns.parquet")
    (settings.path("processed_dir") / "metadata.json").write_text("{}", encoding="utf-8")
    copy = tmp_path / "copy.jsonl"
    copy.write_bytes(record.read_bytes())
    record.unlink()
    assert run_live(settings) == 1
    assert run_live(settings, str(copy)) == 0
    assert "Restored 3 lines" in capsys.readouterr().out


def test_send_file_uses_send_document():
    class Session:
        def post(self, url, data, files, timeout):
            self.got = (url.rsplit("/", 1)[-1], data, files)
            return type("R", (), {"status_code": 200, "json": lambda self: {"ok": True, "result": {}}})()

    s = Session()
    telegram.send_file("TOKEN", "42", "a.jsonl", b"x", "hi", session=s)
    assert s.got == ("sendDocument", {"chat_id": "42", "caption": "hi"}, {"document": ("a.jsonl", b"x")})
