"""A read-only walkthrough. Never select a page or trigger a device action."""
from PyQt6.QtCore import QEvent, QPoint, QSettings, Qt
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from i18n import ENGLISH, get_language, tr

NOTICE = ("โปรแกรมนี้จัดทำเพื่อรวบรวมและวิเคราะห์ข้อมูลการใช้งานเครื่องพิมพ์เท่านั้น "
          "ไม่ได้มีวัตถุประสงค์เพื่อใช้เป็นหลักฐานในการเรียกเก็บค่าบริการตามปริมาณการใช้งาน "
          "กรุณาตรวจสอบข้อมูลก่อนนำไปอ้างอิง")


def notice_text():
    return tr(NOTICE, "KOMI Report collects and analyzes printer usage. "
              "It is not intended as proof of usage for billing. "
              "Please verify the data before using it.")


# Index into SIDEBAR_NAV_ITEMS. The tour never calls a navigation handler.
STEPS = (
    (0, "เปิดโปรแกรมและย่อไว้",
     "เปิด KOMI Report จากเมนู Start แล้วปล่อยให้โปรแกรมทำงานขณะเก็บข้อมูล "
     "เมื่อต้องการคืนพื้นที่หน้าจอ ให้ย่อหน้าต่างและเปิดกลับจากไอคอนในถาดระบบ (Tray) "
     "ถ้าออกจากโปรแกรม ให้ตรวจว่ามีเครื่องอื่นรับช่วงอ่าน"),
    (3, "ตั้งค่าและเพิ่มเครื่องพิมพ์",
     "เปิด ตั้งค่า › ทั่วไป แล้วกด แก้ไข ในหัวข้อเครื่องพิมพ์และราคา "
     "ค้นหาเครื่องหรือเลือกเพิ่ม IP ด้วยตนเอง ตรวจการเชื่อมต่อ รุ่นและหมายเลขเครื่องก่อนบันทึก"),
    (3, "กำหนดเวลาอ่าน",
     "ดูรอบจริงที่ ตั้งค่า › การทำงานอัตโนมัติ ปกติ SNMP ตรวจทุก 5 นาที "
     "เมื่อมิเตอร์เปลี่ยน Web/RAM จะอ่านห่างกันอย่างน้อย 15 นาทีในช่วงปกติ "
     "หรือ 5 นาทีในช่วงเร่งด่วน หากตั้งตารางเองให้ดูเวลาตามตาราง"),
    (0, "ภาพรวม (Dashboard)",
     "เลือกช่วงวันที่ ดูเวลาอ่านล่าสุดและสถานะเครื่องก่อนดูยอดรวม "
     "เลข 0 หมายถึงมิเตอร์ไม่เพิ่มในช่วงที่ตรวจได้ ขีด — หมายถึงข้อมูลยังไม่พอสรุปยอด "
     "วันรายงานของกลุ่มอาจต่างจากวันที่บนเครื่องนี้"),
    (2, "รายงานและส่งออก Excel",
     "เปิดรายงาน เลือกช่วงวันที่และเครื่อง ตรวจยอดรวมกับรายการที่รอตรวจ "
     "แล้วเลือกส่งออก (Export) เพื่อบันทึก Excel ตรวจข้อมูลและช่วงวันที่ก่อนนำไปอ้างอิง"),
    (2, "เมื่อขาดข้อมูลบางวัน",
     "ตัวอย่าง ศุกร์อ่านได้ 1,000 จันทร์อ่านได้ 1,300 ส่วนต่างคือ 300 หน้า "
     "ตารางลงวันอาทิตย์ 300 หน้าพร้อมหมายเหตุ กราฟประมาณวันเสาร์ 150 และวันอาทิตย์ 150 "
     "ทั้งสองมุมมองเป็น 300 หน้าเดียวกัน ห้ามบวกซ้ำ"),
    (2, "ช่องว่างของข้อมูลรายคน",
     "ตรวจข้อมูลรายคนแยกจากยอดของเครื่อง หากขาดค่าของผู้ใช้หรือบัญชี "
     "ให้ดูสถานะรอตรวจ อย่าเฉลี่ย 300 หน้าให้แต่ละคน อย่าเติมชื่อจากเลข ID "
     "และอย่าถือว่ารายการที่ยังไม่ยืนยันเป็นศูนย์"),
    (0, "ส่งต่อหน้าที่อ่าน",
     "ดูบทบาทเครื่องที่แถบด้านข้าง Handoff คือการส่งงานอ่านให้เครื่องอื่นในกลุ่ม "
     "Failover คือการรับช่วงเมื่อเครื่องเดิมไม่พร้อม ตรวจเวลาอ่านล่าสุดและการซิงก์ "
     "ก่อนสรุปว่าเครื่องใหม่รับช่วงแล้ว"),
    (3, "อัปเดตอัตโนมัติ",
     "เปิด ตั้งค่า › ขั้นสูง › อัปเดตโปรแกรม เพื่อตรวจ Auto Update "
     "บันทึกงานก่อนย่อหน้าต่าง ระบบอาจรอให้เครื่องในกลุ่มพร้อมก่อนอัปเดต "
     "กด Help ที่แถบด้านข้างเพื่อดูคำแนะนำนี้อีกครั้ง"),
)

# ใช้ลำดับและปุ่มเป้าหมายชุดเดียวกันทั้งสองภาษา การสลับภาษาจึงไม่เปลี่ยนหน้าที่เปิด
_ENGLISH_STEPS = (
    ("Keep KOMI Report running",
     "Open KOMI Report from Start and keep it running to collect readings. "
     "Minimize the window and reopen it from the system tray. "
     "Before exiting, check that another computer can take over."),
    ("Add a printer",
     "Go to Settings › General and select Edit in the printer and pricing section. "
     "Search for printers or add an IP address manually. Check the connection, "
     "model and serial number before saving."),
    ("Check the reading schedule",
     "Open Settings › Automation. By default, SNMP checks every 5 minutes. "
     "When the meter changes, Web/RAM readings are at least 15 minutes apart "
     "or 5 minutes apart at peak times. Custom schedules take precedence."),
    ("Read the overview",
     "Choose a date range and check the last reading and printer status. "
     "A zero means the meter did not increase over the observed interval. "
     "A dash means there is not enough data. Group reporting dates may differ from local dates."),
    ("Export a report to Excel",
     "In Reports, select the date range and printer. Check the total and any rows "
     "marked for review. Select Export to Excel and verify the dates and figures in the file."),
    ("Understand missing days",
     "A reading of 1,000 on Friday and 1,300 on Monday means 300 pages. "
     "The table records 300 on Sunday with a note. The chart estimates 150 each "
     "for Saturday and Sunday. Both views describe the same 300 pages. Count them only once."),
    ("Review missing account data",
     "Check account details separately from printer totals. If an account is missing "
     "readings, keep it under review. Avoid splitting the 300 pages between accounts, "
     "guessing a name from an ID or treating unverified usage as zero."),
    ("Check which computer is reading",
     "The sidebar shows the current role. A handoff transfers reading to another "
     "computer. Failover lets another computer take over if the reader becomes "
     "unavailable. Check the last reading and sync times to confirm the transfer."),
    ("Automatic updates",
     "Open Settings › Advanced › Application updates. Save your work and minimize "
     "the window. The app may wait for another computer to be ready before updating. "
     "Select Quick guide in the sidebar to replay this tour."),
)


class QuickTour(QFrame):
    KEY = "onboarding/desktop-v1"

    def __init__(self, window, nav, preferences=None):
        super().__init__(window)
        self.hide()
        self.nav = nav
        self.prefs = preferences if preferences is not None else QSettings("KOMI", "Report")
        self.help_button = QPushButton()
        self.help_button.setStyleSheet(
            "QPushButton {color:white;background:#234769;border-radius:6px;padding:6px;}"
            "QPushButton:hover, QPushButton:focus {background:#1866a3;}")
        self.help_button.clicked.connect(self.replay)
        self.setObjectName("quickTour")
        self.setStyleSheet("""
            #quickTour {background:white;border:2px solid #17639b;border-radius:12px;}
            #quickTour QLabel {background:transparent;color:#183047;font-size:14px;}
            #quickTour QLabel#heading {font-weight:700;font-size:18px;}
            #quickTour QLabel#step {color:#125b93;font-weight:600;}
            #quickTour QPushButton {background:#eff5fa;color:#134877;border-radius:6px;padding:7px 14px;}
            #quickTour QPushButton#forward {background:#125b93;color:white;}
            #quickTour QPushButton:disabled {color:#73899d;}
            #quickTour QPushButton:focus {border:2px solid #e79a27;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        self.step, self.title, self.body = QLabel(), QLabel(), QLabel()
        self.step.setObjectName("step")
        self.title.setObjectName("heading")
        for label in (self.step, self.title, self.body):
            label.setWordWrap(True)
            layout.addWidget(label)
        buttons = QHBoxLayout()
        self.skip = QPushButton()
        self.back = QPushButton()
        self.next = QPushButton()
        self.next.setObjectName("forward")
        buttons.addWidget(self.skip)
        buttons.addStretch()
        buttons.addWidget(self.back)
        buttons.addWidget(self.next)
        layout.addLayout(buttons)
        self.skip.clicked.connect(self.finish)
        self.back.clicked.connect(lambda: self.go(self.index - 1))
        self.next.clicked.connect(lambda: self.go(self.index + 1))
        self.index = 0
        for widget in (self.help_button, self.step, self.title, self.body, self.skip, self.back, self.next):
            widget.setProperty("i18n_data", True)
        self.retranslate()
        window.installEventFilter(self)

    def retranslate(self):
        self.help_button.setText(tr("คู่มือเริ่มต้น · Help", "Quick guide"))
        self.skip.setText(tr("ข้าม", "Skip"))
        self.back.setText(tr("ย้อนกลับ", "Back"))
        if not self.isHidden():
            self.go(self.index)

    def offer(self):
        window = self.parentWidget()
        if (window.isVisible() and not window.isMinimized() and self.isHidden()
                and not QApplication.activeModalWidget()
                and not self.prefs.value(self.KEY, False, type=bool)):
            self.replay()

    def replay(self):
        self.go(0)
        self.show()
        self.raise_()
        self.position()
        self.next.setFocus()

    def go(self, index):
        if index >= len(STEPS):
            self.finish()
            return
        self.index = max(0, index)
        target, title, body = STEPS[self.index]
        if get_language() == ENGLISH:
            title, body = _ENGLISH_STEPS[self.index]
        self.step.setText(f"←  {self.nav[target].accessibleName()}     {self.index + 1} / {len(STEPS)}")
        self.title.setText(title)
        self.body.setText(body)
        self.back.setEnabled(self.index > 0)
        self.next.setText(tr("เสร็จสิ้น", "Finish") if self.index == len(STEPS) - 1 else tr("ถัดไป", "Next"))
        self.position()

    def position(self):
        host = self.parentWidget()
        button = self.nav[STEPS[self.index][0]]
        anchor = button.mapTo(host, QPoint(button.width(), button.height() // 2))
        width = min(440, max(300, host.width() - anchor.x() - 24))
        self.ensurePolished()
        inner = width - 2 * self.frameWidth()
        margins = self.layout().contentsMargins()
        content = inner - margins.left() - margins.right()
        for label in (self.step, self.title, self.body):
            label.ensurePolished()
            label.setMinimumHeight(label.heightForWidth(content))
        self.layout().invalidate()
        height = self.layout().totalHeightForWidth(inner) + 2 * self.frameWidth()
        self.setGeometry(max(8, min(anchor.x() + 12, host.width() - width - 8)),
                         max(8, min(anchor.y() - 26, host.height() - height - 8)), width, height)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self.position()
        return super().eventFilter(watched, event)

    def finish(self):
        self.hide()
        self.prefs.setValue(self.KEY, True)
        self.help_button.setFocus()
