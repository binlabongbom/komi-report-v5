"""Native plain-text operator choice; Keep current is always the default."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from i18n import tr
from services.history_preview import stamp
from ui.history_preview import KINDS


def confirm_restore(parent, review):
    box = QMessageBox(parent)
    box.setObjectName("restoreSnapshotReview")
    box.setWindowTitle(tr("ตรวจช่วงข้อมูลก่อนเลือก Backup", "Review saved coverage before choosing a backup"))
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setIcon(QMessageBox.Icon.Warning)
    messages = {
        "missing_intervals": (
            "สำเนาที่เลือกไม่ครอบคลุมบางช่วงที่ฐานปัจจุบันมีหลักฐานยืนยัน หลังเปิดใหม่อาจไม่เห็นช่วงเหล่านี้:",
            "The selected copy does not cover some intervals confirmed in the current database. They may be absent after restart:",
        ),
        "covered": (
            "ช่วงที่มีหลักฐานและเทียบกันได้ยังครอบคลุม ไม่ได้ยืนยันประวัติทั้งหมดหรืออนุมัติการสลับ Collector",
            "Comparable evidenced intervals are covered. This does not confirm all history or approve a Collector cutover.",
        ),
        "incomparable": (
            "เทียบช่วงมิเตอร์ยืนยันไม่ได้ อาจเป็นคนละเครื่อง/บัญชี หรือหลักฐานไม่ครบ จึงไม่สรุปว่าสำเนาเก่าหรือใหม่กว่า",
            "Committed meter coverage cannot be compared: devices/accounts may differ or evidence may be incomplete. No older/newer conclusion is made.",
        ),
        "unreadable": (
            "อ่านหรือตรวจหลักฐานช่วงมิเตอร์ไม่ได้ ยังเลือกสำเนานี้ใช้ครั้งถัดไปไม่ได้ ให้ตรวจผ่านนำเข้าจากสำเนา",
            "Saved meter evidence could not be read or verified. This copy cannot be selected for next startup; review it through Import a copy.",
        ),
    }
    lines = [tr(*messages[review.status])]
    for item in review.missing[:8]:
        identity = " ".join(item.serial.split())
        account = " · " + tr(*KINDS[item.kind]) + (f" {item.subject_id}" if item.subject_id else "")
        first, last = (stamp(value).strftime("%d/%m/%Y %H:%M:%S") for value in (item.first, item.last))
        lines.append(f"• Slot {item.slot + 1} · {identity}{account} · {first} – {last} (+07:00)")
    if len(review.missing) > 8:
        lines.append(tr("ยังมีช่วงอื่น โปรดตรวจสำเนาก่อนเลือก", "More intervals exist; inspect the copy before choosing it"))
    if review.partial and review.status != "unreadable":
        lines.append(tr("บางขอบเขตยังเทียบไม่ได้ ไม่ยืนยันยอดครบช่วง", "Some scopes remain incomparable; full-period totals are unconfirmed"))
    box.setText("\n".join(lines))
    box.setInformativeText(tr(
        "ค่าเริ่มต้นคือคงฐานปัจจุบัน การเลือกใช้จะสร้างสำเนาใหม่ ไม่รวม/ซ่อมยอด และไม่ทับต้นฉบับ\n"
        "นำเข้าจากสำเนาใช้ตรวจชุดแยกได้ โดยยังไม่เปิดใช้ฐานหรือ Collector",
        "Keep current is the default. Choosing a copy creates a new database without merging, repairing or overwriting originals.\n"
        "Import a copy can inspect a separate package without activating its database or Collector.",
    ))
    keep = box.addButton(tr("คงฐานปัจจุบัน", "Keep current database"), QMessageBox.ButtonRole.RejectRole)
    keep.setObjectName("restoreKeepCurrent")
    inspect = box.addButton(tr("ตรวจผ่านนำเข้าจากสำเนา…", "Review through Import a copy…"), QMessageBox.ButtonRole.ActionRole)
    inspect.setObjectName("restoreReviewCopy")
    use = None
    if review.selectable:
        labels = {
            "missing_intervals": ("เลือกใช้สำเนาที่ขาดช่วงนี้", "Choose this copy with missing intervals"),
            "covered": ("เลือกใช้สำเนาแยกนี้", "Choose this separate copy"),
            "incomparable": ("ตั้งใจเลือกเป็นฐานอิสระ", "Intentionally choose an independent database"),
        }
        use = box.addButton(tr(*labels[review.status]), QMessageBox.ButtonRole.AcceptRole)
        use.setObjectName("restoreUseCopy")
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    return "use" if use is not None and box.clickedButton() == use else "import" if box.clickedButton() == inspect else "keep"
