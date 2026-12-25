"""Password entry for the printers explicitly selected in the setup wizard."""
from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from komi_snmp_profiler.device_profiles import WebMeterProtocol, resolve_device_meter_profile
from services.support_diagnostics import diagnose
from ui.styles import setup as setup_styles
from ui.styles import text as text_styles
from ui.styles.tokens import C_ACCENT, C_GREEN, C_RED, C_SECTION_TEXT, C_TEXT2, F_LG, F_MD, F_SM
from widgets import btn, fnt


@dataclass(frozen=True)
class PrinterTarget:
    """A non-secret snapshot used to bind the dialog to its selection."""

    host: str
    serial: str
    name: str
    model: str
    protocol: str
    public_only: bool
    keep_existing: bool
    tls_mode: str = "system"
    tls_fingerprint: str = ""

    @classmethod
    def from_entry(cls, entry: dict) -> PrinterTarget:
        model = entry.get("model") or ""
        protocol = entry.get("web_protocol") or "auto"
        profile = resolve_device_meter_profile(model, web_protocol=protocol)
        public = (profile.web_protocol == WebMeterProtocol.LEGACY_XML_PUBLIC or profile.web_scheme != "https"
                  or entry.get("tls_mode") == "insecure" or bool(entry.get("is_virtual")))
        return cls(entry["host"], entry.get("serial") or "", entry["name"], model, protocol, public,
                   bool(entry.get("password")) and not entry["result"].get("credential_required"),
                   entry.get("tls_mode", "system"), entry.get("tls_fingerprint", ""))


def _password_field(name: str, hint: str) -> QLineEdit:
    field = QLineEdit()
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setAccessibleName(name)
    field.setPlaceholderText(hint)
    field.setClearButtonEnabled(True)
    return field


def missing_serial_message() -> str:
    return tr("ยังอ่าน Serial ไม่ได้ ตรวจ IP แล้วลองใหม่", "Serial unavailable. Check the IP and retry.")


def verification_passed(result: dict) -> bool:
    return bool(result.get("online") and result.get("web_ok") and result.get("snmp_ok", True)
                and not result.get("serial_missing") and result.get("web_auth_state") != "public_fallback")


def account_rejected(result: dict) -> bool:
    """Do not ask for another password on transport, policy or public access failures."""
    if (not result.get("account_supplied") or not result.get("snmp_ok")
            or result.get("identity_changed") or result.get("session_busy") or result.get("public_only")):
        return False
    if result.get("credential_required"):
        reports = (result.get("error") or "",)
    elif result.get("web_auth_state") == "public_fallback":
        reports = result.get("web_warnings") or ()
    else:
        return False
    return any(diagnose(str(report).rpartition("\n\nKOMI Diagnostic v1\n")[-1]).code
               in {"password_rejected", "auth_rejected"} for report in reports)


def factory_option(password: QLineEdit, remember: QCheckBox) -> QCheckBox:
    """The operator explicitly chooses the preset, never place it in an editor."""
    option = QCheckBox(tr("ใช้รหัสโรงงาน", "Use factory password"))
    option.setObjectName("use_factory_password")
    option.setEnabled(not password.text())
    password.textChanged.connect(lambda value: option.setEnabled(not value))
    option.toggled.connect(password.setDisabled)
    option.toggled.connect(remember.setDisabled)
    return option


class PrinterAccessDialog(QDialog):
    """Existing account values are never copied into the shared editor."""

    def __init__(self, targets: tuple[PrinterTarget, ...], parent: QWidget, *, offer_factory: bool = False,
                 manual_retry: bool = False) -> None:
        super().__init__(parent)
        self.targets = targets
        self.manual_retry = manual_retry
        self.setWindowTitle(tr("ตรวจสอบเครื่องที่เลือก", "Verify selected printers"))
        self.setMinimumWidth(510)
        self.resize(570, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        title = QLabel(tr("รหัสผ่านเครื่องพิมพ์", "Printer password"))
        if manual_retry:
            title.setText(tr("เครื่องพิมพ์ปฏิเสธการเข้าสู่ระบบ", "Printer sign-in failed"))
        self.title = title
        self.checking = False
        self.reviewing = False
        self.close_timer = QTimer(self)
        self.close_timer.setSingleShot(True)
        self.close_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.close_timer.timeout.connect(self.accept)
        title.setFont(fnt(F_LG, True))
        title.setStyleSheet(text_styles.label(C_SECTION_TEXT))
        layout.addWidget(title)
        eligible = [t for t in targets if not t.public_only]
        self.single = len(eligible) == 1
        self.shared = _password_field(
            tr("รหัสผ่าน Administrator", "Administrator password"),
            tr("รหัสผ่าน Administrator", "Administrator password") if self.single else
            tr("กรอกรหัสผ่าน Administrator ครั้งเดียว", "Shared administrator password"),
        )
        self.shared.setObjectName("shared_printer_password")
        layout.addWidget(self.shared)
        self.hint = QLabel()
        self.hint.setFont(fnt(F_SM))
        self.hint.setStyleSheet(text_styles.label(C_TEXT2))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        if manual_retry:
            from ui.setup.web_access_guide import admin_advice
            advice = QLabel(admin_advice())
            advice.setWordWrap(True)
            advice.setStyleSheet(text_styles.label(C_TEXT2))
            layout.addWidget(advice)
        self.replace_existing = QCheckBox(tr("ใช้รหัสรวมกันสำหรับเครื่องที่เลือก",
                                            "Use the same password for the selected printers"))
        self.replace_existing.setChecked(True)
        self.replace_existing.setVisible(not self.single and any(t.keep_existing for t in eligible))
        layout.addWidget(self.replace_existing)

        header = QHBoxLayout()
        heading = QLabel(tr(f"เลือกไว้ {len(targets)} เครื่อง", f"Selected printers ({len(targets)})"))
        heading.setFont(fnt(F_MD, True))
        self.heading = heading
        header.addWidget(heading)
        header.addStretch()
        self.separate = btn(tr("ใส่รหัสแยกเครื่อง", "Enter separate passwords"), "outline")
        self.separate.setCheckable(True)
        self.separate.setAutoDefault(False)
        self.separate.setVisible(not self.single)
        header.addWidget(self.separate)
        layout.addLayout(header)

        group = QFrame()
        group.setObjectName("selected_printer_access")
        group.setStyleSheet(setup_styles.PRINTER_ACCESS_GROUP)
        rows = QVBoxLayout(group)
        rows.setContentsMargins(12, 8, 12, 8)
        rows.setSpacing(7)
        self.individual: dict[str, QLineEdit] = {}
        self.status: dict[str, QLabel] = {}
        for index, target in enumerate(targets):
            if index:
                line = QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet(setup_styles.PRINTER_ACCESS_DIVIDER)
                rows.addWidget(line)
            row = QHBoxLayout()
            identity = QVBoxLayout()
            identity.setSpacing(0)
            for value, bold in ((target.name, True), (target.host, False)):
                label = QLabel()
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setProperty("i18n_data", True)
                label.setFont(fnt(F_MD if bold else F_SM, bold))
                label.setText(label.fontMetrics().elidedText(value, Qt.TextElideMode.ElideMiddle, 235))
                label.setAccessibleName(value)
                label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                identity.addWidget(label)
            row.addLayout(identity, 1)
            state = QLabel()
            state.setFont(fnt(F_SM, True))
            state.setStyleSheet(text_styles.label(C_TEXT2 if target.public_only else C_ACCENT))
            self.status[target.host] = state
            row.addWidget(state)
            if not target.public_only and not self.single:
                field = _password_field(tr(f"รหัสผ่านสำหรับ {target.host}", f"Password for {target.host}"), "")
                self.individual[target.host] = field
                field.textChanged.connect(self._refresh)
                field.hide()
                row.addWidget(field, 1)
            rows.addLayout(row)
        layout.addWidget(group)
        self.remember = QCheckBox(tr("จำบัญชีบนคอมนี้สำหรับตั้งค่าใหม่",
                                     "Remember accounts on this computer for future setup"))
        self.remember.setToolTip(tr("จำเฉพาะบัญชีที่กรอกและตรวจสอบสำเร็จในครั้งนี้",
                                    "Only newly entered accounts verified successfully will be saved."))
        self.factory = factory_option(self.shared, self.remember) if offer_factory and not manual_retry else None
        if self.factory is not None:
            layout.addWidget(self.factory)
            self.factory.toggled.connect(self._refresh)
        layout.addWidget(self.remember)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = btn(tr("ยกเลิก", "Cancel"), "outline")
        self.cancel = cancel
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.verify = btn(tr("ตรวจสอบ", "Verify"), "primary")
        self.verify.setDefault(True)
        actions.addWidget(self.verify)
        layout.addLayout(actions)
        self.separate.toggled.connect(self._toggle_rows)
        self.replace_existing.toggled.connect(self._refresh)
        self.shared.textChanged.connect(self._refresh)
        self._refresh()
        self.shared.setFocus()

    def reject(self) -> None:
        if not self.checking:
            super().reject()

    def begin_checks(self) -> None:
        self.checking = True
        if self.factory is not None:
            self.factory.hide()
        self.title.setText(tr("กำลังตรวจสอบเครื่องพิมพ์", "Checking printers"))
        self.hint.setText(tr("กำลังอ่านมิเตอร์ผ่าน SNMP และ Web", "Reading SNMP and Web meters"))
        for widget in (self.shared, self.separate, self.replace_existing, self.remember,
                       self.cancel, self.verify, *self.individual.values()):
            widget.hide()
            widget.setEnabled(False)
        for state in self.status.values():
            state.setFixedWidth(260)
            state.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            state.setFont(fnt(F_MD, True))
            state.setWordWrap(True)
            state.setStyleSheet(text_styles.label(C_ACCENT))
            state.setText(tr("กำลังตรวจสอบ…", "Checking…"))
            state.show()
        self.resize(self.width(), self.minimumSizeHint().height())

    def show_result(self, host: str, result: dict) -> bool:
        state = self.status[host]
        success = verification_passed(result)
        if success:
            message = tr("ผ่าน", "Passed")
        elif result.get("serial_missing"):
            message = missing_serial_message()
        elif result.get("identity_changed"):
            message = tr("Serial เปลี่ยน กรุณายืนยันเครื่องใหม่", "Serial changed. Confirm the printer.")
        elif result.get("session_busy"):
            message = tr("Web มีผู้ใช้งานอยู่", "Web session busy")
        elif result.get("snmp_ok") is False:
            message = tr("SNMP ไม่ผ่าน", "SNMP failed")
            if not result.get("web_ok"):
                message += tr(" · Web ไม่ผ่าน", " · Web failed")
        elif result.get("web_auth_state") == "public_fallback":
            message = tr("เข้า Administrator ไม่สำเร็จ อ่านได้เฉพาะ Public", "Administrator failed. Public access only.")
        else:
            diagnostic = diagnose(str(result.get("error") or "").rpartition("\n\nKOMI Diagnostic v1\n")[-1])
            message = {
                "password_rejected": tr("รหัสผ่านไม่ถูกต้อง", "Password rejected"),
                "auth_rejected": tr("เข้าสู่ระบบไม่สำเร็จ", "Sign-in failed"),
                "admin_required": tr("ต้องใส่รหัส Administrator", "Administrator password required"),
                "credentials_missing": tr("ยังไม่ได้ใส่รหัสผ่าน", "Password required"),
                "operation_failed": tr("ไม่ได้รับผลตรวจ", "No result received"),
            }.get(diagnostic.code, tr(diagnostic.summary, diagnostic.error_code))
            message = tr("Web ไม่ผ่าน · ", "Web failed · ") + message
        state.setStyleSheet(text_styles.label(C_GREEN if success else C_RED))
        state.setText(message)
        return success

    def finish_checks(self, results: dict[str, dict]) -> None:
        total = len(self.targets)
        passed = sum(self.show_result(t.host, results.get(t.host, {})) for t in self.targets)
        self.heading.setText(tr(f"ผ่าน {passed}/{total} เครื่อง", f"{passed}/{total} printers passed"))
        if passed == total:
            self.title.setText(tr("ตรวจสอบผ่านครบทุกเครื่อง", "All printers passed"))
            self.hint.hide()
            self.close_timer.start(1000)
        else:
            self.checking = False
            self.reviewing = True
            self.title.setText(tr(f"ตรวจสอบไม่ผ่าน {total - passed} เครื่อง", f"Failed checks · {total - passed}"))
            self.hint.setText(tr("ดูสาเหตุที่แถวสีแดง หรือปิดเพื่อดูรายละเอียดในตาราง",
                                 "Review the red messages or close to see details in the table."))
            if any(account_rejected(result) for result in results.values()):
                from ui.setup.web_access_guide import admin_advice
                self.hint.setText(self.hint.text() + "\n" + admin_advice())
                self.hint.show()
            self.cancel.setText(tr("ปิด", "Close"))
            self.verify.setText(tr("กลับไปแก้ไข", "Back to edit"))
            self.verify.setDefault(False)
            for widget in (self.cancel, self.verify):
                widget.setEnabled(True)
                widget.show()
            if all(t.public_only for t in self.targets):
                self.verify.hide()
        self.resize(self.width(), self.minimumSizeHint().height())

    def _keep(self, target: PrinterTarget) -> bool:
        if not target.keep_existing or not self.shared.text():
            return target.keep_existing
        return not (self.single or self.replace_existing.isChecked())

    def _refresh(self) -> None:
        if self.manual_retry:
            self.verify.setEnabled(bool(self.shared.text()))
            self.hint.setText(tr("กรอกรหัส Administrator ของเครื่องนี้ แล้วกดตรวจสอบ",
                                 "Enter the administrator password for this printer, then select Verify."))
            self.status[self.targets[0].host].setText(tr("รอรหัสผ่าน", "Password required"))
            return
        if self.factory is not None and self.factory.isChecked():
            self.hint.setText(tr("กดตรวจสอบเพื่อใช้รหัสโรงงานกับเครื่องนี้", "Verify to use the factory password for this printer."))
            self.status[self.targets[0].host].setText(tr("รหัสโรงงาน", "Factory password"))
            return
        uses_shared = False
        for target in self.targets:
            field = self.individual.get(target.host)
            if target.public_only:
                caption = tr("อ่านแบบ Public", "Public access")
            elif self._keep(target):
                caption = tr("ใช้รหัสเดิม", "Keep existing password")
            else:
                caption = (tr("ใช้รหัสด้านบน", "Use password above") if self.single
                           else tr("ใช้รหัสร่วม", "Use shared password"))
                uses_shared |= not (self.separate.isChecked() and field and field.text())
            self.status[target.host].setText(caption)
            if field:
                field.setPlaceholderText(caption)
        ignored = bool(self.shared.text()) and not uses_shared
        self.verify.setEnabled(not ignored)
        if ignored:
            self.hint.setText(tr("ไม่มีเครื่องที่ใช้รหัสร่วม ล้างช่องด้านบนหรือเปลี่ยนการเลือก",
                                 "No printer uses the shared password. Clear it or change your selection."))
        elif self.separate.isChecked():
            self.hint.setText(tr("กรอกเฉพาะเครื่องที่ใช้รหัสต่างกัน ช่องว่างจะใช้รหัสตามที่ระบุในแถว",
                                 "Only enter different passwords below. Blank fields use the indicated option."))
        else:
            self.hint.setText(tr("เว้นว่างเพื่อใช้บัญชีเดิมหรืออ่านแบบ Public",
                                 "Leave blank to use a saved account or read as Public."))

    def _toggle_rows(self, expanded: bool) -> None:
        self.separate.setText(
            tr("กลับไปใช้รหัสร่วม", "Use shared password") if expanded else
            tr("ใส่รหัสแยกเครื่อง", "Enter separate passwords")
        )
        for host, field in self.individual.items():
            self.status[host].setVisible(not expanded)
            field.setVisible(expanded)
        self._refresh()
        if expanded:
            next(iter(self.individual.values())).setFocus()
        else:
            self.shared.setFocus()

    def password_for(self, target: PrinterTarget) -> str:
        if target.public_only:
            return ""
        if self.separate.isChecked() and target.host in self.individual:
            override = self.individual[target.host].text()
            if override:
                return override
        if self._keep(target):
            return ""
        return self.shared.text()

    def clear_fields(self) -> None:
        # The parent keeps dialog wrappers alive until the end of setup.
        for field in (self.shared, *self.individual.values()):
            field.setText("")
