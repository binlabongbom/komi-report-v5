"""ใช้รายงานจริงบนสองฐานจำลอง การสลับเครื่องอ่านต้องไม่แบ่งแถวหรือเสียฐานเดิม"""
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta

import pytest

import database
import test_group_calendar_peers as peers
import test_roster_fleet as fleet
from test_roster_evidence import DAY, _subject


@pytest.fixture
def explicit(monkeypatch):
    def named(*args):
        return [replace(c, subject_name_source="counter" if c.subject_name else None)
                for c in _subject(*args)]
    monkeypatch.setattr(fleet, "_subject", named)


@pytest.mark.parametrize("kind,old,new,values", [
    ("account", "Before", "After", [9, 9, 10]),
    ("user", "Team", "TEAM", [100, 110, 115]),
    ("account", "Team", "001", [8, 9, 10]),
    ("user", "Team", "123", [7, 8, 9]),
    ("user", "001", "1", [2, 5, 6]),
])
def test_same_id_keeps_original_baseline_and_latest_spelling(tmp_path, explicit, kind, old, new, values):
    names = [old, new if values[1] == values[0] else old, new]
    schedule = [(i*10, v+100, [(1, names[i], v)]) for i, v in enumerate(values)]
    expected = values[-1] - values[0]
    for path in fleet._fleet(tmp_path, [schedule], kind=kind):
        database.set_db_path(path)
        for start, end in ((DAY, DAY), (DAY.replace(day=1), DAY.replace(day=28))):
            summary, rows = peers._http(start, end)
            assert summary["totals"]["usage"] == expected
            [row] = rows
            assert (row["subject_name"], row["usage"], row["latest_total"], row["needs_review"]) == (
                new, expected, values[-1], False)
            _, sheet = fleet._book(tmp_path / f"{path.stem}-{start}.xlsx", start, end)
            assert [(r[0], r[-2], r[-1]) for r in sheet] == [(new, expected, "พร้อมใช้")]
        [item] = peers._desktop_users(DAY)
        assert (item["name"], item["usage"], item["review"]) == (new, expected, False)
        with closing(sqlite3.connect(path)) as db:
            history = db.execute("SELECT document_json FROM web_observations ORDER BY julianday(observed_at)")
            assert [json.loads(s)["payload"]["reading"]["counters"][-1]["subject_name"]
                    for s, in history] == names


def test_rename_over_midnight_uses_latest_name_inside_selected_period(tmp_path, explicit):
    previous = DAY - timedelta(days=1)
    schedule = [(-1440, 100, [(1, "Old", 10)]), (-1200, 110, [(1, "Old", 20)]),
                (0, 112, [(1, "001", 22)]), (10, 115, [(1, "001", 25)])]
    for path in fleet._fleet(tmp_path, [schedule], kind="account"):
        database.set_db_path(path)
        for start, end, label, total in ((previous, previous, "Old", 10), (DAY, DAY, "001", 5),
                                         (previous, DAY, "001", 15)):
            _, rows = peers._http(start, end)
            assert [(r["subject_name"], r["usage"], r["needs_review"]) for r in rows] == [(label, total, False)]
            _, sheet = fleet._book(tmp_path / f"{path.stem}-{start}-{end}.xlsx", start, end)
            assert [(r[0], r[-2]) for r in sheet] == [(label, total)]


def test_rename_across_group_and_local_midnight_preserves_both_days(tmp_path):
    yesterday = peers.FEB - timedelta(days=1)
    for path in peers._pair(tmp_path, readers="AABBBBAA", names=["First"]*3 + ["Second"]*5):
        database.set_db_path(path)
        for start, end, total in ((yesterday, yesterday, 3), (peers.FEB, peers.FEB, 5),
                                  (yesterday, peers.FEB, 8)):
            summary, rows = peers._http(start, end)
            assert summary["totals"]["usage"] == total
            assert [(r["subject_name"], r["usage"]) for r in rows] == [("Second", total)]
            _, sheet = fleet._book(tmp_path / f"{path.stem}-{start}-{end}.xlsx", start, end)
            assert [(r[0], r[-2]) for r in sheet] == [("Second", total)]


def test_local_poll_rename_emits_once_on_saved_read_even_across_restart(tmp_path):
    from test_background_polling import FakeProbe, FakeReader
    from services.background_polling import BackgroundPollingCoordinator
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.subject_history import SubjectDailyCacheStore

    repo = DeviceConfigRepository()
    repo.replace_all([DeviceConfig(0, "Printer", "192.0.2.10", serial="SERIAL-1", last_total=100)])
    notices = []
    labels = iter(["A", "B", "B", "B"])

    class Reader(FakeReader):
        def read(self, host):
            reading = super().read(host)
            name = next(labels)
            return replace(reading, counters=tuple(replace(c, subject_name=name, subject_name_source="counter")
                                                   if c.subject_type else c for c in reading.counters))

    for count in [3, 1]:
        poll = BackgroundPollingCoordinator(repo, probe=FakeProbe(), reader=Reader(),
            cache=DailyCacheStore(tmp_path / "cache"), subject_cache=SubjectDailyCacheStore(tmp_path / "subjects"))
        poll.subject_renamed.connect(notices.append)
        try:
            for _ in range(count):
                assert poll._poll_device(repo.get(0), force_web=True)
        finally:
            poll.executor.shutdown()
    assert len(notices) == 1
    [change] = notices[0]
    assert change[:5] == ("Printer", "user", "1", "A", "B") and change[-2:] == (42, 42)


@pytest.mark.parametrize("kind,new,latest,shown", [
    ("account", "001", 9, True), ("user", "New", 12, True),
    ("account", "New", 8, False), ("user", "", 9, False), ("user", "Old", 10, False),
])
def test_rename_notice_only_after_local_commit_not_replication(tmp_path, explicit, kind, new, latest, shown):
    from services.subject_rename_notice import committed_renames

    # รอบสุดท้ายเป็นของ B ทั้งสองฝั่งได้ journal เดียวกัน
    schedule = [(0, 99, [(1, "Old", 8)]), (10, 100, [(1, "Old", 9)]),
                (20, 104, [(1, new, latest)])]
    a, b = fleet._fleet(tmp_path, [schedule], kind=kind)
    with closing(sqlite3.connect(b)) as db:
        current, prior = (json.loads(raw) for raw, in db.execute(
            "SELECT document_json FROM web_observations ORDER BY julianday(observed_at) DESC LIMIT 2"))
    assert not committed_renames(a, current)
    assert not committed_renames(b, prior)
    changes = committed_renames(b, current)
    assert bool(changes) is shown
    if shown:
        [item] = changes
        assert item[:5] == ("Printer 1", kind, "1", "Old", new)
        assert item[-2:] == (9, latest)


@pytest.mark.parametrize("language", ["th", "en"])
def test_modeless_rename_notice_shows_interval_not_a_fictitious_split(language):
    from PyQt6.QtWidgets import QWidget
    from PyQt6.QtCore import Qt
    from ui.rename_notice import RenameNotice
    import i18n
    previous = i18n.get_language()
    window = QWidget()
    window.resize(900, 600)
    window.show()
    try:
        i18n.set_language(language)
        presenter = RenameNotice(window, None, window)
        presenter.show((("Printer 2", "user", "7", "<Old>", "001", fleet.START,
                         fleet.START + timedelta(minutes=5), 9, 10),))
        label = presenter.banner
        assert label.isVisible() and label.textFormat() == Qt.TextFormat.PlainText
        assert all(x in label.text() for x in ("Printer 2", "<Old> → 001", "9 → 10",
                    fleet.START.astimezone().strftime("%d/%m/%Y"), "1 หน้า" if language == "th" else "1 page"))
        assert label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert presenter.timer.isActive() and presenter.timer.isSingleShot()
        presenter.timer.timeout.emit()
        assert not label.isVisible()
        window.hide()
        presenter.show((("Printer 2", "user", "7", "001", "Team", fleet.START,
                         fleet.START + timedelta(minutes=5), 10, 11),))
        assert not window.isVisible() and not label.isVisible()
    finally:
        window.close()
        i18n.set_language(previous)
