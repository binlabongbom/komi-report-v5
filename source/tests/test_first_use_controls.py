from types import SimpleNamespace

from PyQt6.QtWidgets import QApplication, QComboBox, QLabel

import database
from services.timeline_gaps import Gap
from ui.pages.overview import PageOverviewV2
from ui.pages.reading_timeline import _gap_detail
from ui.shared_settings_confirmation import SharedSettingsConfirmation


def test_delayed_primary_discovery_does_not_restart_after_setup_closes(tmp_path, monkeypatch):
    from PyQt6.QtCore import Qt

    from ui.setup.wizard import SetupWizardV5

    app = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    calls = []
    monkeypatch.setattr(SetupWizardV5, "_start_secondary_discovery", lambda window: calls.append(window))
    try:
        database.set_db_path(tmp_path / "wizard.db")
        database.init_db()
        wizard = SetupWizardV5(legacy_source_paths=[])
        wizard.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        wizard._discover_on_first_page()
        assert not calls
        wizard.show()
        wizard._discover_on_first_page()
        assert calls == [wizard]
        wizard.close()
        wizard._discover_on_first_page()
        assert calls == [wizard]
        wizard.deleteLater()
        app.processEvents()
    finally:
        database.set_db_path(original)


def test_pinned_values_follow_selection_and_distinguish_zero_from_no_reading():
    app = QApplication.instance() or QApplication([])
    page = PageOverviewV2(lambda: {})
    device = {"slot": 0, "pinned_readings": {"Pages": 101, "Empty": 0, "Missing": None}}
    panel = page._pinned_reading(device)
    chooser = panel.findChild(QComboBox)
    value = panel.findChild(QLabel)
    assert value.text() == "101"
    chooser.setCurrentText("Empty")
    assert value.text() == "0"
    chooser.setCurrentText("Missing")
    assert value.text() == "—"
    rebuilt = page._pinned_reading(device)
    assert rebuilt.findChild(QComboBox).currentText() == "Missing"
    panel.close()
    rebuilt.close()
    page.close()
    app.processEvents()


def test_missing_timeline_stages_offer_different_next_actions():
    details = [_gap_detail(Gap(lane, 60, 65, (0, "S"), "Printer A"), show_action=True)
               for lane in ("snmp", "web", "db")]
    for text in details:
        assert "Printer A" in text and "01:00:00" in text and "01:05:00" in text
    actions = [text.splitlines()[-1] for text in details]
    assert len(set(actions)) == 3 and "SNMP" in actions[0] and "Web" in actions[1]


def test_settings_confirmation_only_mentions_group_for_another_active_member(tmp_path):
    app = QApplication.instance() or QApplication([])
    previous = database.get_db_path()
    path = tmp_path / "membership.db"
    database.set_db_path(path)
    try:
        database.init_db()
        preview = SimpleNamespace(database_path=path, changes={})
        def title():
            dialog = SharedSettingsConfirmation(preview)
            result = dialog.windowTitle()
            dialog.close()
            return result
        local_title = title()
        with database._open() as conn:
            conn.execute("INSERT OR REPLACE INTO web_observation_state(key,value) VALUES('origin','here')")
            for member, origin, revoked in (("self", "here", 0), ("old", "away", 1)):
                conn.execute("INSERT INTO lan_peer_members(member_id,origin,fingerprint,document,revoked) VALUES(?,?,?,?,?)",
                             (member, origin, member, "{}", revoked))
        assert title() == local_title
        with database._open() as conn:
            conn.execute("UPDATE lan_peer_members SET revoked=0 WHERE member_id='old'")
        assert title() != local_title
    finally:
        database.set_db_path(previous)
        app.processEvents()
