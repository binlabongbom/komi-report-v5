from hashlib import sha256
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QLabel

import i18n
from test_selected_printer_access import wizard, _open
from ui.setup.web_access_guide import WebAccessGuide, advice, needs_guide
from ui.setup.workers import DeviceTestResult


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("choice", ["retry", "changed", "close"])
def test_guide_only_for_current_check_and_explicit_retry(wizard, language, choice):
    saved = i18n.get_language()
    try:
        i18n.set_language(language)
        wizard.stack.setCurrentIndex(1)
        dialog = _open(wizard)
        dialog.begin_checks()
        for i, e in enumerate(wizard._selected_entries()):
            result = dict(online=True, snmp_ok=True, total=0, serial=e["serial"], model=e["model"],
                          web_ok=i != 1, session_busy=i == 1)
            wizard._test_result(DeviceTestResult(wizard._test_generation, e["host"], i, result))
        wizard._test_finished()
        entry = wizard._selected_entries()[1]
        guide = wizard._web_guide
        assert isinstance(guide, WebAccessGuide) and guide.isVisible() and not dialog.isVisible()
        text = "\n".join(w.text() for w in guide.findChildren(QLabel))
        assert entry["name"] in text and "Administrator Mode" in text and "PKI Settings" in text
        assert "Admin. Mode and User Mode" in text and "Enable SSL Version" in text
        assert ("หากมีการเข้าสู่ระบบค้างอยู่" if language == "th" else "if a session is still open") in text
        assert not guide.image.pixmap().isNull()
        assert guide.retry.isVisible() and guide.close_button.isVisible()
        wizard._test_all.assert_not_called()
        if choice == "changed":
            entry["serial"] = "REPLACED"
        (guide.close_button if choice == "close" else guide.retry).click()
        assert wizard._web_guide is None
        if choice == "retry":
            wizard._test_all.assert_called_once_with(only_host=entry["host"], allow_restore=True)
        else:
            wizard._test_all.assert_not_called()
    finally:
        i18n.set_language(saved)


def test_only_show_for_observed_snmp_meter_and_failed_web():
    result = dict(snmp_ok=True, web_ok=False, total=0)
    assert needs_guide(result)
    assert needs_guide(dict(result, web_ok=True, web_auth_state="public_fallback"))
    for override in (dict(total=None), dict(total=False), dict(snmp_ok=False),
                     dict(serial_missing=True), dict(identity_changed=True), dict(web_ok=True)):
        assert not needs_guide(dict(result, **override))
    messages = {advice(dict(result, error="Code: " + code)) for code in
                ("password_rejected", "auth_rejected", "connection_timeout", "tls_certificate",
                 "tls_handshake", "dns_failed")}
    assert len(messages) == 6
    assert not any("PKI" in reason for reason in messages)
    image = Path(__file__).resolve().parents[2] / "docs" / "web-connection-ssl-setting-c554e.png"
    assert sha256(image.read_bytes()).hexdigest() == "25a0366659da86e77d731e94138a5080228e4db0d5d7c48e5432cdc6a5e5b4ab"
