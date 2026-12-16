"""Verify the operator's Setup workflow without a network or a real account."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit

import database
from komi_snmp_profiler.connectors import WebConnectionAuthenticationError, WebCounterCollection
from komi_snmp_profiler.credential_store import SessionCredentialStore
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.device_config import DeviceConfig, DeviceConfigRepository
from ui.setup import workers
from ui.setup.wizard import SetupWizardV5


@pytest.fixture
def wizard(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    database.set_db_path(tmp_path / "selection.db")
    database.init_db()
    setup = SetupWizardV5(legacy_source_paths=[])
    setup.repository = DeviceConfigRepository(SessionCredentialStore())
    setup.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    show = setup._open_wizard_child

    def hidden_child(dialog, on_finished=None):
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        return show(dialog, on_finished)

    monkeypatch.setattr(setup, "_open_wizard_child", hidden_child)
    monkeypatch.setattr(setup, "_show_wizard_message", Mock())
    monkeypatch.setattr(setup, "_test_all", Mock())
    for i, model in enumerate(("C368", "C458", "C450i", "C450i"), 1):
        setup._upsert_discovered({
            "host": f"192.0.2.{i}", "model": f"bizhub {model}", "serial": f"QA{i}",
        }, select=i <= 3)
    try:
        yield setup
    finally:
        if setup._access_prompt:
            setup._access_prompt.reject()
        setup.close()
        setup.deleteLater()
        app.processEvents()
        database.set_db_path(original)


def _open(wizard):
    wizard.test_button.click()
    dialog = wizard._access_prompt
    assert dialog is not None
    assert not dialog.shared.text()
    assert dialog.shared.echoMode() == QLineEdit.EchoMode.Password
    assert not dialog.remember.isChecked()
    assert not dialog.separate.isChecked()
    assert wizard._thread is None
    return dialog


def test_verify_once_for_selected_only(wizard):
    dialog = _open(wizard)
    assert len(dialog.targets) == 3 and not dialog.separate.isHidden()
    assert all(field.isHidden() for field in dialog.individual.values())
    wizard.test_button.click()
    assert wizard._access_prompt is dialog
    dialog.shared.setText("fixture-shared")
    wizard._test_all.assert_not_called()
    assert not any(row["password"] for row in wizard.discovered_devices)
    dialog.verify.click()
    wizard._test_all.assert_called_once_with(allow_restore=True)
    assert wizard._access_prompt is None and not dialog.shared.text()
    assert [d.password for d in wizard._configs()] == ["fixture-shared"] * 3
    assert not wizard.discovered_devices[3]["password"]
    assert all(not r["remember_account"] for r in wizard._selected_entries())
    assert "fixture-shared" not in repr(wizard.results)


def test_override_only_one_printer_and_keep_explicit_opt_in(wizard):
    dialog = _open(wizard)
    dialog.shared.setText("fixture-common")
    dialog.separate.click()
    field = dialog.individual["192.0.2.2"]
    assert not field.isHidden() and field.echoMode() == QLineEdit.EchoMode.Password
    field.setText("fixture-individual")
    dialog.remember.click()
    dialog.verify.click()
    assert {d.host: d.password for d in wizard._configs()} == {
        "192.0.2.1": "fixture-common", "192.0.2.2": "fixture-individual", "192.0.2.3": "fixture-common",
    }
    assert all(r["remember_account"] for r in wizard._selected_entries())
    assert not field.text() and not dialog.shared.text()
    wizard._test_all.assert_called_once()


def test_individual_passwords_without_shared_value(wizard):
    dialog = _open(wizard)
    dialog.separate.click()
    for i, field in enumerate(dialog.individual.values()):
        field.setText(f"fixture-{i}")
    dialog.verify.click()
    assert [d.password for d in wizard._configs()] == ["fixture-0", "fixture-1", "fixture-2"]


def test_return_to_shared_ignores_hidden_edits(wizard):
    dialog = _open(wizard)
    dialog.shared.setText("fixture-shared")
    dialog.separate.click()
    dialog.individual["192.0.2.3"].setText("fixture-separate")
    dialog.separate.click()
    dialog.verify.click()
    assert [d.password for d in wizard._configs()] == ["fixture-shared"] * 3


def test_shared_password_defaults_to_checked_and_can_be_unchecked(wizard):
    wizard.discovered_devices[0].update(username="specific", password="fixture-private")
    dialog = _open(wizard)
    assert not dialog.replace_existing.isHidden() and dialog.replace_existing.isChecked()
    assert dialog.replace_existing.text() in (
        "ใช้รหัสรวมกันสำหรับเครื่องที่เลือก", "Use the same password for the selected printers",
    )
    assert all(not field.text() for field in dialog.individual.values())
    dialog.replace_existing.click()
    dialog.shared.setText("fixture-common")
    dialog.verify.click()
    devices = wizard._configs()
    assert devices[0].username == "specific"
    assert [d.password for d in devices] == ["fixture-private", "fixture-common", "fixture-common"]
    dialog = _open(wizard)
    assert dialog.replace_existing.isChecked()
    dialog.shared.setText("fixture-new")
    assert dialog.verify.isEnabled()
    dialog.verify.click()
    assert [d.password for d in wizard._configs()] == ["fixture-new"] * 3


def test_blank_shared_keeps_existing_and_individual_override_takes_priority(wizard):
    for i, row in enumerate(wizard._selected_entries()):
        row["password"] = f"fixture-{i}"
    dialog = _open(wizard)
    assert dialog.replace_existing.isChecked() and not dialog.remember.isChecked()
    dialog.verify.click()
    assert [d.password for d in wizard._configs()] == ["fixture-0", "fixture-1", "fixture-2"]
    dialog = _open(wizard)
    dialog.shared.setText("fixture-common")
    dialog.separate.click()
    dialog.individual["192.0.2.2"].setText("fixture-override")
    dialog.verify.click()
    assert [d.password for d in wizard._configs()] == ["fixture-common", "fixture-override", "fixture-common"]


def test_escape_does_not_change_or_test_anything(wizard):
    wizard.discovered_devices[1].update(password="fixture-existing", remember_account=True)
    previous = [dict(r) for r in wizard.discovered_devices]
    dialog = _open(wizard)
    dialog.shared.setText("fixture-common")
    dialog.separate.click()
    field = dialog.individual["192.0.2.2"]
    field.setText("fixture-individual")
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.shared.text() and not field.text()
    assert wizard._access_prompt is None and wizard.discovered_devices == previous
    wizard._test_all.assert_not_called()
    _open(wizard).reject()


@pytest.mark.parametrize("change", ["order", "selection", "serial"])
def test_never_apply_to_stale_selection(wizard, change):
    dialog = _open(wizard)
    dialog.shared.setText("fixture-common")
    if change == "order":
        wizard.discovered_devices.reverse()
    elif change == "selection":
        wizard._set_device_selected(0, False)
    else:
        wizard.discovered_devices[0]["serial"] = "CHANGED"
    dialog.verify.click()
    wizard._test_all.assert_not_called()
    wizard._show_wizard_message.assert_called_once()
    assert not any(entry["password"] for entry in wizard.discovered_devices)
    assert not dialog.shared.text()


def test_only_eligible_printers_receive_password(wizard):
    first, second, _ = wizard._selected_entries()
    first.update(web_protocol="legacy_xml_public")
    second.update(model="KONICA MINOLTA bizhub C3350i")
    dialog = _open(wizard)
    assert dialog.separate.isHidden() and not dialog.individual
    dialog.shared.setText("fixture-single")
    dialog.verify.click()
    assert [d.password for d in wizard._configs()] == ["", "", "fixture-single"]
    wizard._set_device_selected(2, False)
    wizard._test_all.reset_mock()
    wizard.test_button.click()
    assert wizard._access_prompt is None
    wizard._test_all.assert_called_once_with()


@pytest.mark.parametrize("reason", [
    {"credential_required": True}, {"public_only": True},
    {"identity_changed": True}, {"web_auth_state": "public_fallback"},
])
def test_do_not_reuse_a_rejected_or_inapplicable_password(wizard, reason):
    dialog = _open(wizard)
    dialog.shared.setText("fixture-common")
    dialog.remember.click()
    dialog.verify.click()
    device = wizard._configs()[0]
    wizard._test_result(device.slot, {"online": True, "web_ok": False, **reason})
    first = wizard._selected_entries()[0]
    assert not first["password"] and not first["remember_account"] and first["skip_restore"]
    assert wizard._selected_entries()[1]["password"] == "fixture-common"
    wizard._test_all.assert_called_once()


@pytest.mark.parametrize("changed", [True, False])
def test_worker_rechecks_identity_and_public_profile(monkeypatch, changed):
    device = DeviceConfig(0, "Fixture", "192.0.2.3", model="bizhub C450i", serial="QA", password="fixture")
    probe = SimpleNamespace(oid_values=(), total=25, model="bizhub C3350i", serial="OTHER" if changed else "QA")
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(return_value=probe))
    monkeypatch.setattr(workers.pipeline_log, "append", Mock())
    reader = Mock()
    reader.return_value.read.return_value = SimpleNamespace(
        source="fixture", auth_state=WebAuthState.PUBLIC, warnings=(), counters=(),
    )
    monkeypatch.setattr(workers, "MeterReader", reader)
    result = workers.DeviceTestWorker([device])._test(device)
    assert result["identity_changed"] is changed and result["public_only"]
    if changed:
        reader.assert_not_called()
        assert not result["web_ok"]
    else:
        assert result["web_ok"]
        reader.assert_called_once()
        assert reader.call_args.args[0].load(device.host) is None


def _finish_verification(wizard, dialog):
    dialog.verify.click()
    assert dialog.checking and wizard._access_prompt is dialog
    assert dialog.shared.isHidden() and not dialog.shared.text()
    assert not dialog.verify.isEnabled()
    for _ in range(500):
        if wizard._thread is None:
            break
        QTest.qWait(10)
    assert wizard._thread is None


def _setup_office(wizard, monkeypatch, model="KONICA MINOLTA bizhub C450i"):
    import os
    from services import setup_lab_default as defaults

    for key in tuple(os.environ):
        if key.startswith("KOMI_SETUP_LAB_"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(defaults, "PUBLIC_DEFAULT", "fixture-only")
    wizard._set_device_selected(0, False)
    wizard._set_device_selected(1, False)
    row = wizard._selected_entries()[0]
    wizard._discovery_result(dict(host=row["host"], serial=row["serial"], model=model, total=42))
    return row


@pytest.mark.parametrize("route", ["KONICA MINOLTA bizhub C450i", "bizhub C650i", "KONICAMINOLTA bizhub C360i", "rejected"])
def test_company_factory_one_approved_device_without_typing(wizard, monkeypatch, route):
    from komi_snmp_profiler.connectors import WebCounterCollection
    row = _setup_office(wizard, monkeypatch, "bizhub C360i" if route == "rejected" else route)
    monkeypatch.setattr(wizard, "_test_all", SetupWizardV5._test_all.__get__(wizard))
    mock_review = Mock()
    monkeypatch.setattr(wizard, "_show_review_step", mock_review)
    probe = SimpleNamespace(oid_values=(), total=42, serial=row["serial"], model=row["model"])
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(return_value=probe))
    log = Mock()
    monkeypatch.setattr(workers.pipeline_log, "append", log)
    admin = Mock(return_value=WebCounterCollection(
        (WebCounterValue("counter.total.total", "Total", 42, "Total", "fixture"),),
        "fixture", WebAuthState.ADMIN))
    if route == "rejected":
        admin.side_effect = WebConnectionAuthenticationError("Rejected", diagnostic_code="password_rejected")
    public = Mock(side_effect=WebConnectionAuthenticationError("Denied", diagnostic_code="admin_required"))
    monkeypatch.setattr("komi_snmp_profiler.meter.WebConnectionCounterConnector.collect_result", public)
    monkeypatch.setattr("komi_snmp_profiler.meter.AuthenticatedWebConnectionCounterConnector.collect_with_credential", admin)
    assert not row["password"] and not admin.called
    wizard._secondary_auto_review = True
    wizard.secondary_candidate = SimpleNamespace()
    wizard.secondary_enrollment = SimpleNamespace(payload={"devices": [dict(row)]}, close=Mock())
    row["result"] = dict(synced_from_primary=True, online=False, web_ok=False,
                         serial=row["serial"], model=row["model"])
    wizard._test_all()
    assert wizard._access_prompt is None
    for _ in range(500):
        if wizard._thread is None:
            break
        QTest.qWait(10)
    assert wizard._thread is None
    admin.assert_called_once()
    assert "fixture-only" not in repr((wizard.results, log.call_args_list))
    if route == "rejected":
        assert not row["password"] and row["result"]["credential_required"]
        manual = wizard._access_prompt
        assert manual is not None and manual.isVisible() and manual.manual_retry
        assert manual.factory is None and not manual.shared.text() and not manual.verify.isEnabled()
        assert row["skip_restore"] and not wizard._secondary_auto_review
        manual.verify.click()
        manual.reject()
        assert wizard._access_prompt is None
        admin.assert_called_once()
    else:
        assert row["password"] == "fixture-only" and row["result"]["web_ok"]
        assert not row["remember_account"] and row["credential_origin"] == "public_factory_default"
        mock_review.assert_called_once()


@pytest.mark.parametrize("action", ["cancel", "verify", "row", "change", "multiple", "other_vendor"])
def test_factory_option_only_for_explicit_single_printer(wizard, monkeypatch, action):
    from PyQt6.QtWidgets import QCheckBox
    row = _setup_office(wizard, monkeypatch)
    if action == "row":
        wizard._device_table_action(2, 5)
        dialog = wizard._wizard_child_dialogs[-1]
        option = dialog.findChild(QCheckBox, "use_factory_password")
        assert option and not option.isChecked()
        option.click()
        wizard._test_all.assert_not_called()
        dialog.accept()
        wizard._test_all.assert_called_once_with(use_factory=True)
        return
    if action == "multiple":
        wizard._set_device_selected(1, True)
    if action == "other_vendor":
        row["result"]["model"] = "Other vendor"
    dialog = _open(wizard)
    if action in ("multiple", "other_vendor"):
        assert dialog.factory is None
        return
    assert dialog.factory and not dialog.factory.isChecked()
    dialog.factory.click()
    assert not dialog.shared.isEnabled() and not dialog.shared.text()
    wizard._test_all.assert_not_called()
    if action == "cancel":
        dialog.reject()
    else:
        if action == "change":
            row["serial"] = "OTHER"
        dialog.verify.click()
    if action == "verify":
        wizard._test_all.assert_called_once_with(use_factory=True)
    else:
        wizard._test_all.assert_not_called()
    assert not row["password"]


@pytest.mark.parametrize("mismatch", ["vendor", "serial", "transport", "multiple", "public"])
def test_factory_worker_checks_selected_identity_and_reports_transport_failure(monkeypatch, mismatch):
    from komi_snmp_profiler.connectors import WebConnectionTlsError
    from services import setup_lab_default
    monkeypatch.setattr(setup_lab_default, "PUBLIC_DEFAULT", "fixture-only")
    device = DeviceConfig(0, "Fixture", "192.0.2.3", serial="QA", model="bizhub C450i")
    model = {"vendor": "Unrelated", "public": "bizhub C3350i"}.get(mismatch, device.model)
    probe = SimpleNamespace(model=model, serial="OTHER" if mismatch == "serial" else "QA", total=1, oid_values=())
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(return_value=probe))
    monkeypatch.setattr(workers.pipeline_log, "append", Mock())
    reader, tls = Mock(), Mock()
    reader.return_value.read.side_effect = WebConnectionTlsError("TLS handshake failed")
    monkeypatch.setattr(workers, "MeterReader", reader)
    monkeypatch.setattr(workers, "server_certificate_fingerprint", tls, raising=False)
    devices = [device, device] if mismatch == "multiple" else [device]
    result = workers.DeviceTestWorker(devices, use_factory=True)._test(device)
    assert not result["web_ok"]
    assert reader.call_count == int(mismatch == "transport")
    tls.assert_not_called()


def test_three_printer_verification_through_worker_with_one_different_password(wizard, monkeypatch):
    # Use the real setup worker and replace just the printer responses.
    network = Mock(side_effect=AssertionError("Unexpected network call"))
    monkeypatch.setattr("socket.socket.connect", network)
    monkeypatch.setattr(wizard, "_test_all", SetupWizardV5._test_all.__get__(wizard))
    devices = {d.host: d for d in wizard._configs()}

    def probe(host):
        device = devices[host]
        return SimpleNamespace(oid_values=(), total=17, model=device.model, serial=device.serial)

    def response(host, account, *, scheme="https"):
        assert scheme == "https"
        expected = "fixture-different" if host == "192.0.2.3" else "fixture-common"
        if account.password != expected:
            raise WebConnectionAuthenticationError("Rejected", diagnostic_code="password_rejected")
        return WebCounterCollection(
            (WebCounterValue("counter.total.total", "Total", 17, "Total", "fixture"),),
            "fixture", WebAuthState.ADMIN,
        )

    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(side_effect=probe))
    log = Mock()
    monkeypatch.setattr(workers.pipeline_log, "append", log)
    admin = Mock(side_effect=response)
    public = Mock(side_effect=WebConnectionAuthenticationError("Public denied", diagnostic_code="admin_required"))
    monkeypatch.setattr("komi_snmp_profiler.meter.AuthenticatedWebConnectionCounterConnector.collect_with_credential", admin)
    monkeypatch.setattr(
        "komi_snmp_profiler.meter.LegacyAuthenticatedWebConnectionCounterConnector.collect_with_credential", admin,
    )
    monkeypatch.setattr("komi_snmp_profiler.meter.WebConnectionCounterConnector.collect_result", public)
    dialog = _open(wizard)
    dialog.remember.click()
    dialog.shared.setText("fixture-common")
    admin.assert_not_called()
    _finish_verification(wizard, dialog)
    results = [entry["result"] for entry in wizard._selected_entries()]
    assert [r["web_ok"] for r in results] == [True, True, False], [r.get("error") for r in results]
    assert admin.call_count == 3 and public.call_count == 1
    assert not wizard._selected_entries()[2]["password"]
    store = wizard.repository.credential_store
    keys = [workers.setup_account_ref(d.host, d.serial, workers.TlsPolicy()) for d in devices.values()]
    assert [bool(store.load(key)) for key in keys] == [True, True, False]
    QTest.qWait(1100)
    assert wizard._access_prompt is dialog and dialog.isVisible() and dialog.reviewing
    assert dialog.status["192.0.2.3"].text() in ("Web ไม่ผ่าน · รหัสผ่านไม่ถูกต้อง", "Web failed · Password rejected")
    dialog.verify.click()
    assert wizard._access_prompt is not dialog
    dialog = _open(wizard)
    dialog.separate.click()
    dialog.individual["192.0.2.3"].setText("fixture-different")
    dialog.remember.click()
    _finish_verification(wizard, dialog)
    assert admin.call_count == 6 and public.call_count == 1
    assert dialog.close_timer.interval() == 1000 and dialog.close_timer.isActive()
    QTest.qWait(700)
    assert wizard._access_prompt is dialog and dialog.isVisible()
    QTest.qWait(450)
    assert wizard._access_prompt is None and not dialog.isVisible()
    assert all(entry["result"]["web_ok"] for entry in wizard._selected_entries())
    assert [store.load(key).password for key in keys] == ["fixture-common", "fixture-common", "fixture-different"]
    network.assert_not_called()
    assert not any(value in repr((wizard.results, log.call_args_list))
                   for value in ("fixture-common", "fixture-different"))


def test_all_selected_saved_accounts_skip_password_form(wizard):
    from komi_snmp_profiler.credential_store import AdminCredential
    entries = wizard._selected_entries()
    for index, entry in enumerate(entries):
        wizard.repository.credential_store.save(wizard._setup_account_ref(entry),
                                               AdminCredential(password=f"fixture-local-{index}"))
    wizard.test_button.click()
    assert wizard._access_prompt is None
    wizard._test_all.assert_called_once_with(allow_restore=True)
    entries[1]["skip_restore"] = True
    wizard._test_all.reset_mock()
    assert _open(wizard).factory is None
    wizard._test_all.assert_not_called()


@pytest.mark.parametrize("action", ["enter", "cancel", "deselect", "replaced", "tls_change"])
def test_retry_only_targets_rejected_row_and_never_resends_automatically(wizard, monkeypatch, action):
    row = _setup_office(wizard, monkeypatch)
    wizard._set_device_selected(0, True)
    devices = wizard._configs()
    other = wizard.discovered_devices[0]
    old = dict(other)
    device = next(d for d in devices if d.host == row["host"])
    wizard._test_result(workers.DeviceTestResult(
        generation=wizard._test_generation, host=device.host, slot=device.slot,
        payload={"online": True, "account_supplied": True, "credential_required": True,
                 "web_ok": False, "snmp_ok": True, "error": "Error Code: KOMI-AUTH-003"},
        used_factory=True, connection_key=workers.device_test_key(device)))
    wizard._test_finished()
    dialog = wizard._access_prompt
    assert dialog and dialog.manual_retry and dialog.factory is None
    assert [t.host for t in dialog.targets] == [row["host"]]
    assert not dialog.shared.text() and not dialog.verify.isEnabled()
    assert not row["password"] and row["skip_restore"]
    wizard._test_all.assert_not_called()
    dialog.shared.setText("replacement-fixture")
    if action == "deselect":
        wizard._set_device_selected(2, False)
    if action == "replaced":
        row["serial"] = "CHANGED"
    if action == "tls_change":
        row.update(tls_mode="fingerprint", tls_fingerprint="1" * 64)
    if action == "cancel":
        dialog.reject()
    else:
        dialog.verify.click()
    if action == "enter":
        wizard._test_all.assert_called_once_with(only_host=row["host"])
        assert row["password"] == "replacement-fixture"
    else:
        wizard._test_all.assert_not_called()
        assert not row["password"]
    assert other == old and not dialog.shared.text()


@pytest.mark.parametrize("code, supplied, expect", [
    ("KOMI-AUTH-003", True, True), ("KOMI-AUTH-002", True, True),
    ("KOMI-AUTH-004", False, False), ("KOMI-AUTH-006", True, False),
    ("KOMI-TLS-007", True, False), ("KOMI-TLS-008", True, False),
])
def test_rejection_requires_an_actual_authentication_failure(code, supplied, expect):
    from ui.setup.printer_access import account_rejected
    report = "Error Code: " + code
    for outcome in (dict(credential_required=True, error=report),
                    dict(web_auth_state="public_fallback", web_warnings=(report,))):
        assert account_rejected(dict(snmp_ok=True, account_supplied=supplied, **outcome)) == expect


@pytest.mark.parametrize("model", ["C450i", "C360i", "C650i"])
def test_first_primary_one_click_is_explicit_and_bound_to_selection(wizard, monkeypatch, model):
    row = _setup_office(wizard, monkeypatch, "KONICA MINOLTA bizhub " + model)
    wizard._enter_device_step()
    button = wizard.factory_button
    assert not button.isHidden() and button.isEnabled() and not button.autoDefault()
    assert "รหัสโรงงาน" in button.text() or "factory password" in button.text()
    assert not row["password"] and wizard._access_prompt is None
    wizard._test_all.assert_not_called()
    button.click()
    wizard._test_all.assert_called_once_with(use_factory=True)
    assert wizard._access_prompt is None and not row["password"]


@pytest.mark.parametrize("change", ["serial", "multiple", "busy", "saved", "enrolled", "edit", "attempted", "other"])
def test_first_primary_never_applies_one_click_to_another_target(wizard, monkeypatch, change):
    from komi_snmp_profiler.credential_store import AdminCredential
    row = _setup_office(wizard, monkeypatch)
    wizard._enter_device_step()
    assert wizard.factory_button.isEnabled()
    if change == "serial":
        row["serial"] = "CHANGED"
    elif change == "multiple":
        wizard._set_device_selected(0, True)
    elif change == "busy":
        row["result"]["session_busy"] = True
    elif change == "saved":
        wizard.repository.credential_store.save(wizard._setup_account_ref(row), AdminCredential(password="fixture"))
    elif change == "enrolled":
        wizard.secondary_candidate = SimpleNamespace()
    elif change == "edit":
        wizard.edit_mode = True
    elif change == "attempted":
        wizard._lab_factory_attempted.add(row["host"])
    else:
        row["result"]["model"] = "Other"
    wizard.factory_button.click()
    wizard._test_all.assert_not_called()
    assert wizard._access_prompt is None
    if change != "serial":
        assert wizard.factory_button.isHidden()
    if change == "saved":
        wizard.test_button.click()
        wizard._test_all.assert_called_once_with(allow_restore=True)


def test_first_primary_other_options_keeps_manual_and_public_paths(wizard, monkeypatch):
    _setup_office(wizard, monkeypatch)
    wizard._enter_device_step()
    dialog = _open(wizard)
    assert dialog.factory is None
    dialog.verify.click()
    wizard._test_all.assert_called_once_with(allow_restore=True)


@pytest.mark.parametrize("first_run", [False, True])
def test_rejection_closes_progress_then_verifies_only_typed_replacement(wizard, monkeypatch, first_run):
    from komi_snmp_profiler.connectors import WebCounterCollection
    row = _setup_office(wizard, monkeypatch)
    monkeypatch.setattr(wizard, "_test_all", SetupWizardV5._test_all.__get__(wizard))
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(return_value=SimpleNamespace(
        oid_values=(), total=42, serial=row["serial"], model=row["model"])))
    monkeypatch.setattr(workers.pipeline_log, "append", Mock())
    admin = Mock(side_effect=[
        WebConnectionAuthenticationError("Rejected", diagnostic_code="auth_rejected"),
        WebCounterCollection((WebCounterValue("counter.total.total", "Total", 42, "Total", "fixture"),),
                             "fixture", WebAuthState.ADMIN),
    ])
    public = Mock(side_effect=WebConnectionAuthenticationError("Denied", diagnostic_code="admin_required"))
    monkeypatch.setattr("komi_snmp_profiler.meter.WebConnectionCounterConnector.collect_result", public)
    monkeypatch.setattr("komi_snmp_profiler.meter.AuthenticatedWebConnectionCounterConnector.collect_with_credential", admin)
    if first_run:
        wizard._enter_device_step()
        wizard.factory_button.click()
        original = wizard._access_prompt
        assert original.checking and original.shared.isHidden() and original.factory is None
        assert not wizard.factory_button.isEnabled()
        wizard.factory_button.click()
        for _ in range(500):
            if wizard._thread is None:
                break
            QTest.qWait(10)
        assert wizard._thread is None
    else:
        original = _open(wizard)
        original.factory.click()
        _finish_verification(wizard, original)
    manual = wizard._access_prompt
    assert manual is not None and manual is not original and not original.isVisible()
    assert manual.manual_retry and not manual.verify.isEnabled()
    assert admin.call_count == 1 and not row["password"]
    manual.shared.setText("new-fixture")
    assert admin.call_count == 1
    _finish_verification(wizard, manual)
    assert admin.call_count == 2 and public.call_count == 1
    assert row["result"]["web_ok"] and row["password"] == "new-fixture"
    assert not manual.shared.text() and "new-fixture" not in repr(wizard.results)
    manual.close_timer.stop()
    manual.accept()


def test_selected_row_never_applies_preset_to_other_printers(wizard, monkeypatch):
    from PyQt6.QtWidgets import QCheckBox
    row = _setup_office(wizard, monkeypatch, "KONICA MINOLTA bizhub C360i")
    wizard._set_device_selected(0, True)
    wizard._device_table_action(2, 5)
    dialog = wizard._wizard_child_dialogs[-1]
    dialog.findChild(QCheckBox, "use_factory_password").click()
    dialog.accept()
    wizard._test_all.assert_called_once_with(use_factory=True, only_host=row["host"])


def test_company_enrollment_does_not_match_discovery_or_changed_identity(wizard, monkeypatch):
    row = _setup_office(wizard, monkeypatch, "KONICA MINOLTA bizhub C360i")
    wizard._secondary_auto_review = True
    wizard.secondary_enrollment = SimpleNamespace(payload={"devices": [dict(row)]}, close=Mock())
    assert not wizard._enrolled_factory(row)
    row["result"]["synced_from_primary"] = True
    assert wizard._enrolled_factory(row)
    for key in ("serial", "host", "tls_fingerprint"):
        original = row[key]
        row[key] = "OTHER"
        assert not wizard._enrolled_factory(row)
        row[key] = original


def test_new_serial_requires_fresh_confirmation_before_using_web(wizard, monkeypatch):
    monkeypatch.setattr(wizard, "_test_all", SetupWizardV5._test_all.__get__(wizard))
    wizard._set_device_selected(0, False)
    wizard._set_device_selected(1, False)
    probe = SimpleNamespace(oid_values=(), total=21, model="bizhub C450i", serial="REPLACEMENT")
    monkeypatch.setattr(workers.SnmpTotalProbe, "read", Mock(return_value=probe))
    monkeypatch.setattr(workers.pipeline_log, "append", Mock())
    reader = Mock()
    reader.return_value.read.return_value = MeterReading.create(
        "192.0.2.3", [WebCounterValue("counter.total.total", "Total", 21, "Total", "fixture")],
        "fixture", WebAuthState.ADMIN, [],
    )
    monkeypatch.setattr(workers, "MeterReader", reader)
    device = wizard._selected_entries()[0]
    for phase in ("old", "confirmed"):
        dialog = _open(wizard)
        dialog.shared.setText(f"fixture-{phase}")
        _finish_verification(wizard, dialog)
        assert device["serial"] == "REPLACEMENT"
        if phase == "old":
            reader.assert_not_called()
            assert not device["password"] and device["result"]["identity_changed"]
            assert dialog.reviewing and dialog.isVisible()
            dialog.cancel.click()
    reader.assert_called_once()
    assert reader.call_args.args[0].load(device["host"]).password == "fixture-confirmed"
    assert device["result"]["web_ok"]


def test_popup_keeps_partial_reads_open_and_only_advances_after_success(wizard, monkeypatch):
    wizard.stack.setCurrentIndex(1)
    advance = Mock()
    monkeypatch.setattr(wizard, "_next", advance)
    dialog = _open(wizard)
    dialog.begin_checks()
    ok = {"online": True, "web_ok": True, "snmp_ok": True}
    targets = dialog.targets
    pending = dialog.status[targets[0].host].text()
    assert dialog.show_result(targets[2].host, ok)
    assert dialog.status[targets[0].host].text() == pending
    assert dialog.status[targets[2].host].text() != pending
    dialog.reject()
    assert dialog.isVisible()
    for entry in wizard._selected_entries():
        entry["result"] = dict(ok)
    wizard._selected_entries()[0]["result"].update(snmp_ok=False)
    wizard._selected_entries()[1]["result"].update(web_auth_state="public_fallback")
    wizard._test_finished()
    assert "SNMP" in dialog.status[targets[0].host].text()
    assert "Public" in dialog.status[targets[1].host].text()
    assert dialog.reviewing and not dialog.close_timer.isActive()
    assert not wizard.next_button.isEnabled()
    advance.assert_not_called()
    dialog.cancel.click()
    for entry in wizard._selected_entries():
        entry["result"] = dict(ok)
    dialog = _open(wizard)
    dialog.begin_checks()
    wizard._test_finished()
    QTest.qWait(750)
    advance.assert_not_called()
    assert dialog.isVisible()
    QTest.qWait(450)
    assert not dialog.isVisible()
    advance.assert_called_once_with()
