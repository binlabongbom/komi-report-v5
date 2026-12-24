"""A read-only walkthrough. Never select a page or trigger a device action."""
from PyQt6.QtCore import QEvent, QPoint, QSettings, Qt
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

NOTICE = ("โปรแกรมนี้จัดทำเพื่อรวบรวมและวิเคราะห์ข้อมูลการใช้งานเครื่องพิมพ์เท่านั้น "
          "ไม่ได้มีวัตถุประสงค์เพื่อใช้เป็นหลักฐานในการเรียกเก็บค่าบริการตามปริมาณการใช้งาน "
          "กรุณาตรวจสอบข้อมูลก่อนนำไปอ้างอิง")

# Index into SIDEBAR_NAV_ITEMS. The tour never calls a navigation handler.
STEPS = (
    (0, "เปิดโปรแกรมและย่อไว้",
     "เปิด KOMI Report จากเมนู Start แล้วปล่อยให้โปรแกรมทำงานขณะเก็บข้อมูล "
     "เมื่อต้องการคืนพื้นที่หน้าจอ ให้ย่อหน้าต่างและเปิดกลับจากไอคอนในถาดระบบ (Tray) "
     "ถ้าออกจากโปรแกรม ให้ตรวจว่ามีเครื่องอื่นรับช่วงอ่าน"),
    (3, "ตั้งค่าและเพิ่มเครื่องพิมพ์",
     "ในเมนูตั้งค่า เลือกเพิ่มเครื่องพิมพ์ (MFP) ด้วย IP แล้วตรวจการเชื่อมต่อ "
     "ตรวจชื่อรุ่นและหมายเลขเครื่องก่อนบันทึก แล้วดูสถานะในเมนูอุปกรณ์"),
    (3, "กำหนดเวลาอ่าน",
     "ค่าตั้งต้นของ SNMP คือทุก 5 นาที ส่วน Web/RAM ในเวลาทำงานคือทุก 15 นาที "
     "และทุก 5 นาทีในช่วงเร่งด่วน เปิดตารางเวลาอ่านในตั้งค่าเพื่อกำหนดวันและช่วงเวลาเอง "
     "ตรวจรอบจริงที่ใช้อยู่ก่อนเปลี่ยนค่า"),
    (0, "ภาพรวม (Dashboard)",
     "เลือกช่วงวันที่ ดูเวลาอ่านล่าสุดและสถานะเครื่องก่อนดูยอดรวม "
     "เลข 0 หมายถึงมีข้อมูลยืนยันว่าไม่มีการใช้ ส่วนขีด — หมายถึงยังไม่มีข้อมูลให้แสดง "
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


class QuickTour(QFrame):
    KEY = "onboarding/desktop-v1"

    def __init__(self, window, nav, preferences=None):
        super().__init__(window)
        self.hide()
        self.nav = nav
        self.prefs = preferences if preferences is not None else QSettings("KOMI", "Report")
        self.help_button = QPushButton("คู่มือเริ่มต้น · Help")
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
        self.skip = QPushButton("ข้าม")
        self.back = QPushButton("ย้อนกลับ")
        self.next = QPushButton("ถัดไป")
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
        window.installEventFilter(self)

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
        self.step.setText(f"←  {self.nav[target].accessibleName()}     {self.index + 1} / {len(STEPS)}")
        self.title.setText(title)
        self.body.setText(body)
        self.back.setEnabled(self.index > 0)
        self.next.setText("เสร็จสิ้น" if self.index == len(STEPS) - 1 else "ถัดไป")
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
