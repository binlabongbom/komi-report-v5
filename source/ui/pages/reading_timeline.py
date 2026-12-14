"""Plan and recorded evidence on one local-time axis."""
from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import QDate, QPointF, QRectF, QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from i18n import tr
from services.activity_timeline import load_day
from ui.background_read import LatestRead
from ui.numeric_inputs import NumericDateEdit
from ui.styles.reports import LEGACY_FILTER_INPUTS
from widgets import ChevronComboBox, btn, paint_chevron

LANES = (
    ("plan", "แผนอ่านและบันทึก", "Plan", "#345981"),
    ("snmp", "SNMP", "SNMP", "#2068C5"),
    ("web", "Web Report", "Web Report", "#008497"),
    ("user", "User / Account", "User / Account", "#8054C5"),
    ("db", "ฐานข้อมูล", "Database", "#158256"),
    ("settings", "เปลี่ยนการตั้งค่า", "Settings", "#BE710D"),
    ("window", "ย่อ / ซ่อนหน้าต่าง", "Window", "#B5478D"),
    ("app", "เปิด / ปิดโปรแกรม", "Application", "#415573"),
)
LABELS = {
    "snmp": ("SNMP · มิเตอร์", "SNMP · Meter"), "snmp_error": ("อ่าน SNMP ไม่สำเร็จ", "SNMP failed"),
    "web": ("Web Report · ตัวนับ", "Web Report · Counters"), "web_error": ("อ่าน Web ไม่สำเร็จ", "Web failed"),
    "user": ("User / Account · บัญชี", "User / Account · Accounts"),
    "db_web": ("บันทึก Web ลงฐานข้อมูล", "Web saved to database"),
    "db_snapshot": ("บันทึกผลซิงค์ลงฐานข้อมูล", "Sync saved to database"),
    "db_day": ("บันทึกยอดรายวัน", "Daily meter saved"), "db_ledger": ("บันทึกบัญชีค่าใช้จ่าย", "Ledger entry saved"),
    "db_error": ("บันทึก Web ไม่สำเร็จ", "Web was not saved"),
    "minimize": ("ย่อหน้าต่าง", "Minimized"), "restore": ("แสดงหน้าต่างอีกครั้ง", "Restored"),
    "tray": ("ซ่อนที่ถาดระบบ", "Hidden in system tray"), "open": ("เปิดโปรแกรม", "Application opened"),
    "close": ("ปิดโปรแกรม", "Application closed"), "handoff": ("ปิดหน้าต่างและส่งต่อให้ตัวเก็บเบื้องหลัง", "Closed and handed over to agent"),
    "setup": ("เปลี่ยนการตั้งค่าเครื่องพิมพ์", "Printer setup changed"),
    "schedule": ("เปลี่ยนตารางการอ่าน", "Reading schedule changed"),
    "pricing": ("เปลี่ยนการตั้งค่าราคา", "Pricing changed"), "billing": ("เปลี่ยนวันตัดรอบ", "Billing day changed"),
    "waste": ("เปลี่ยนอัตรากระดาษเสีย", "Waste rate changed"),
    "network": ("เปลี่ยนการตั้งค่า Web", "Web settings changed"),
    "registration": ("เปลี่ยนโหมดลงทะเบียน", "Registration mode changed"),
    "preferences": ("เปลี่ยนการตั้งค่าโปรแกรม", "Preferences changed"),
    "storage": ("เปลี่ยนตำแหน่งฐานข้อมูล", "Database location changed"),
    "parser": ("เปลี่ยนการแปลค่ามิเตอร์", "Meter mapping changed"),
    "autostart": ("เปลี่ยนการเริ่มอัตโนมัติ", "Auto-start changed"),
    "language": ("เปลี่ยนภาษา", "Language changed"),
    "web_access": ("เปลี่ยนรหัสเข้า Web", "Web password changed"),
    "password": ("เปลี่ยนรหัสตั้งค่า", "Settings password changed"),
}


def _clock(minute):
    value = int(minute)
    return f"{value // 60:02d}:{value % 60:02d}"


def _detail(mark):
    label = tr(*LABELS[mark.kind])
    if mark.amount is not None:
        label += f" {mark.amount:,}"
    return "   ·   ".join(t for t in (mark.at.strftime("%H:%M:%S.%f")[:-3], mark.printer, label, mark.reference) if t)


def _gap_detail(gap, *, show_action=False):
    reason = {
        "snmp": tr("ขาดการอ่าน SNMP ตามแผน", "Scheduled SNMP reading missing"),
        "web": tr("ขาดการอ่าน Web ตามแผน", "Expected Web reading missing"),
        "db": tr("อ่านสำเร็จ แต่ไม่พบข้อมูลรอบนี้ในฐานข้อมูล", "Read succeeded but no matching database record was found"),
    }[gap.lane]
    def clock(minute):
        return f"{_clock(minute)}:{int(minute * 60) % 60:02d}"
    line = f"{clock(gap.start)} – {clock(gap.end)}   ·   {gap.printer}   ·   {reason}"
    if show_action:
        action = {
            "snmp": tr("ตรวจ IP และการเชื่อมต่อ SNMP ในหน้าอุปกรณ์ แล้วกดอ่านจากเครื่อง", "Check the IP and SNMP connection in Devices, then read from printers."),
            "web": tr("ตรวจการเชื่อมต่อ Web และบัญชีบนเครื่องพิมพ์ แล้วกดอ่านจากเครื่อง", "Check Web connectivity and the printer account, then read from printers."),
            "db": tr("ดูเหตุการณ์การบันทึกในช่วงนี้ แล้วไปที่ ขั้นสูง → ฐานข้อมูล เพื่อตรวจฐานข้อมูล", "Check save events in this interval, then use Advanced → Database to check the database."),
        }[gap.lane]
        line += "\n    " + action
    return line


def _mode(band):
    return {"Normal": tr("ปกติ", "Normal"), "Peak": tr("เร่งด่วน", "Peak"),
            "ไม่ได้ตั้งเวลาอ่าน": tr("ไม่มีรอบอ่าน", "No schedule")}.get(band.mode, band.mode)


def _plan(band):
    if band.snmp == "—":
        return _mode(band)
    return "   ·   ".join((_mode(band), band.snmp, band.web,
                           tr("บันทึกเมื่อได้ผล Web ที่ตรวจสอบได้", "Save verified Web results")))


class TimelineDate(NumericDateEdit):
    def paintEvent(self, event):
        super().paintEvent(event)
        paint_chevron(self)


class TimeChart(QWidget):
    selected = pyqtSignal(float)
    zoomed = pyqtSignal(float)
    left, top = 165, 36

    def __init__(self):
        super().__init__()
        self.setMinimumSize(490, 258)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName(tr("แผนและผลการอ่านตามเวลา", "Reading plan and events by time"))
        self.day = self.cursor_at = None
        self.selected_lane = None
        self.start, self.span = 0, 1440
        self.marks, self.bands, self.gaps = (), (), ()

    @property
    def plot_width(self):
        return self.width() - self.left - 68

    @property
    def row_height(self):
        return (self.height() - self.top - 8) / len(LANES)

    def x(self, minute):
        return self.left + (minute - self.start) * self.plot_width / self.span

    def _hit(self, point):
        minute = self.start + (point.x() - self.left) * self.span / self.plot_width
        row = int((point.y() - self.top) // self.row_height)
        if not (0 <= row < len(LANES) and self.start <= minute <= self.start + self.span):
            return None, None
        return row, min(minute, self.start + self.span - 0.0001)

    def nearby(self, minute, lane=None):
        tolerance = max(5 / 60, 5 * self.span / self.plot_width)
        return [m for m in self.marks if abs(m.minute - minute) <= tolerance and (not lane or m.lane == lane)]

    def gaps_at(self, minute, lane):
        radius = 2 * self.span / self.plot_width
        return [g for g in self.gaps if g.lane == lane and g.start - radius <= minute <= g.end + radius]

    def _target(self, row, minute):
        self.selected_lane = LANES[row][0]
        gaps = self.gaps_at(minute, self.selected_lane)
        if gaps:
            gap = min(gaps, key=lambda g: max(g.start - minute, minute - g.end, 0))
            return max(self.start, min(self.start + self.span - .0001, max(gap.start, min(minute, gap.end))))
        near = self.nearby(minute, self.selected_lane)
        return min(near, key=lambda m: abs(m.minute - minute)).minute if near else minute

    def mouseMoveEvent(self, event):
        row, minute = self._hit(event.position())
        text = ""
        if row == 0:
            band = next((b for b in self.bands if b.start <= minute < b.end), None)
            if band:
                text = f"{_clock(band.start)}–{_clock(band.end)}   " + _plan(band).replace("   ·   ", "\n")
        elif row is not None:
            gaps = self.gaps_at(minute, LANES[row][0])
            near = self.nearby(minute, LANES[row][0])
            if gaps:
                text = "\n".join(_gap_detail(g) for g in gaps[:5])
            elif near:
                text = "\n".join(_detail(m) for m in near[:5])
                if len(near) > 5:
                    text += f"\n+{len(near) - 5}"
        self.setCursor(Qt.CursorShape.PointingHandCursor if text else Qt.CursorShape.ArrowCursor)
        if text:
            from html import escape
            QToolTip.showText(event.globalPosition().toPoint(), "<div>" + escape(text).replace("\n", "<br>") + "</div>", self)
        else:
            QToolTip.hideText()

    def mousePressEvent(self, event):
        row, minute = self._hit(event.position())
        if row is not None and event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self._target(row, minute))

    def mouseDoubleClickEvent(self, event):
        row, minute = self._hit(event.position())
        if minute is not None and event.button() == Qt.MouseButton.LeftButton:
            self.zoomed.emit(self._target(row, minute))

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#D4E0EB"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        font = self.font()
        center = Qt.AlignmentFlag.AlignCenter

        def text(rect, label, color="#253B52", size=13, bold=False, align=center):
            font.setPixelSize(size)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(rect, align, label)

        right, h = self.x(self.start + self.span), self.row_height
        text(QRectF(16, 0, self.left - 20, self.top), tr("เวลาท้องถิ่น", "Local time"), "#60758A", 12,
             align=Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        text(QRectF(right + 14, 0, 49, self.top), tr("ครั้ง", "Count"), "#60758A", 12)
        step = {1440: 120, 360: 60, 60: 10}[self.span]
        if self.plot_width * step / self.span < 52:
            step *= 2
        for i, (_key, th, en, color) in enumerate(LANES):
            y = self.top + i * h
            if i % 2 == 0:
                p.fillRect(QRectF(1, y, self.width() - 2, h), QColor("#F5F8FC"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(15, y + h/2 - 5, 10, 10), 3, 3)
            text(QRectF(34, y, self.left - 36, h), tr(th, en), size=13, bold=True,
                 align=Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        for minute in range(self.start, self.start + self.span + 1, step):
            x = self.x(minute)
            text(QRectF(x - 25, 0, 50, self.top), _clock(minute), "#506781", 12)
            p.setPen(QPen(QColor("#DFE7EF"), 1))
            p.drawLine(QPointF(x, self.top), QPointF(x, self.height() - 8))
        p.setClipRect(QRectF(self.left, self.top, self.plot_width, self.height() - self.top - 8))
        for band in self.bands:
            x1, x2 = max(self.left, self.x(band.start)), min(right, self.x(band.end))
            if x2 <= x1:
                continue
            off = band.snmp == "—"
            dark = band.mode in ("Peak", "ช่วงเร่งด่วน")
            color = "#DFE6EE" if off else "#243F64" if dark else "#476E99"
            bar = QRectF(x1, self.top + 4, max(1, x2 - x1 - 1), h - 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(bar, 3, 3)
            title = _mode(band)
            if bar.width() > 172 and not off:
                title += "  ·  " + band.snmp
            elif dark and bar.width() < 60:
                title = tr("เร่ง", "Peak")
            if bar.width() > p.fontMetrics().horizontalAdvance(title) + 12:
                text(bar, title, "#63778C" if off else "#FFFFFF", 12, True)
        p.setClipping(False)
        for i, (key, _, _, color) in enumerate(LANES[1:], 1):
            y = self.top + (i + .5) * h
            marks = [m for m in self.marks if m.lane == key]
            p.fillRect(QRectF(self.left, y - 1, self.plot_width, 2), QColor("#E9EFF5"))
            # Keep the bottom of each lane clear of success ticks. A missing
            # printer remains visible even if two others read at the same time.
            for gap in self.gaps:
                if gap.lane != key:
                    continue
                x1 = min(right - 4, max(self.left, self.x(gap.start)))
                x2 = min(right, max(x1 + 4, self.x(gap.end)))
                p.fillRect(QRectF(x1, y - h * .32, x2 - x1, h * .64), QColor("#FCD9DC"))
                p.fillRect(QRectF(x1, y + h * .20, x2 - x1, max(4, h * .15)), QColor("#D12438"))
            count = 0
            for m in marks:
                x = min(right - 2, max(self.left + 2, self.x(m.minute)))
                if m.kind.endswith("_error"):
                    continue
                count += 1
                tint = {"close": "#B63239", "handoff": "#B63239", "restore": "#748BA2"}.get(m.kind, color)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(tint))
                width = 4 if key in ("snmp", "web", "db", "user") else 7
                p.drawRoundedRect(QRectF(x - width/2, y - h*.25, width, h*.5), 1.8, 1.8)
            for m in marks:
                if m.kind.endswith("_error"):
                    x = self.x(m.minute)
                    p.setPen(QPen(QColor("#C12633"), 2.5))
                    for sign in (1, -1):
                        p.drawLine(QPointF(x-4, y-4*sign), QPointF(x+4, y+4*sign))
            text(QRectF(right + 12, y - h/2, 50, h), f"{count:,}" if count else "—",
                 color if count else "#92A3B5", 13, True)
        now = datetime.now()
        current = now.hour * 60 + now.minute + now.second / 60
        for minute, color, style in (
                (current if self.day == now.date() else None, "#CE5F23", Qt.PenStyle.DashLine),
                (self.cursor_at, "#203954", Qt.PenStyle.SolidLine)):
            if minute is not None and self.start <= minute < self.start + self.span:
                x = self.x(minute)
                p.setPen(QPen(QColor(color), 1.2, style))
                p.drawLine(QPointF(x, self.top - 2), QPointF(x, self.height() - 7))
        p.end()


class ReadingTimeline(QWidget):
    def __init__(self):
        super().__init__()
        self.data = None
        self.reader = LatestRead(self)
        self.reader.ready.connect(self._loaded)
        self.reader.failed.connect(self._failed)
        self.follow_today = True
        self.filters = QWidget(self)
        filters = QHBoxLayout(self.filters)
        filters.setContentsMargins(0, 0, 0, 0)
        self.printer = ChevronComboBox()
        self.printer.setMinimumWidth(212)
        self.printer.setMaximumWidth(230)
        self.printer.setStyleSheet(LEGACY_FILTER_INPUTS)
        self.printer.setAccessibleName(tr("เลือกเครื่องพิมพ์", "Printer"))
        self.date = TimelineDate(QDate.currentDate())
        self.date.setAccessibleName(tr("วันที่ตรวจสอบ", "Timeline date"))
        self.date.setCalendarPopup(True)
        self.date.setMaximumDate(QDate.currentDate())
        self.date.setStyleSheet("QDateEdit{background:white;color:#223B56;border:1px solid #BAC9D9;"
                                "border-radius:6px;padding:4px 9px;min-height:26px;min-width:114px;font-size:13px;}"
                                "QDateEdit::drop-down{border:0;width:32px;}"
                                "QDateEdit::down-arrow{image:none;width:0;height:0;}")
        self.today = btn(tr("วันนี้", "Today"), "outline")
        self.today.clicked.connect(self._today)
        for widget in (self.printer, self.date, self.today):
            filters.addWidget(widget)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        bar = QHBoxLayout()
        self.head = QLabel()
        self.head.setStyleSheet("color:#1B3856;font-size:15px;font-weight:700;")
        self.head.setProperty("i18n_data", True)
        bar.addWidget(self.head)
        bar.addStretch()
        self.previous = btn("‹", "outline")
        self.next = btn("›", "outline")
        self.scale = ChevronComboBox()
        self.scale.setStyleSheet(LEGACY_FILTER_INPUTS)
        self.scale.setAccessibleName(tr("ช่วงเวลา", "Time span"))
        for hours in (24, 6, 1):
            self.scale.addItem(f"{hours} " + tr("ชั่วโมง", "hours" if hours != 1 else "hour"), hours * 60)
        for button, direction in ((self.previous, -1), (self.next, 1)):
            button.setFixedWidth(36)
            button.setAccessibleName(tr("ช่วงก่อนหน้า", "Earlier") if direction < 0 else tr("ช่วงถัดไป", "Later"))
            button.clicked.connect(lambda _, d=direction: self._move(d))
        for widget in (self.previous, self.scale, self.next):
            bar.addWidget(widget)
        root.addLayout(bar)
        self.chart = TimeChart()
        root.addWidget(self.chart, 1)
        self.hint = QLabel()
        self.hint.setStyleSheet("color:#526A83;font-size:12px;")
        self.hint.setProperty("i18n_data", True)
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setProperty("i18n_data", True)
        self.details.setAccessibleName(tr("รายละเอียดเหตุการณ์", "Event details"))
        self.details.setStyleSheet("background:#F6F9FD;color:#193954;border:1px solid #D4E0EB;"
                                   "border-radius:6px;padding:4px;font-size:13px;")
        self.details.setFixedHeight(108)
        root.addWidget(self.details)
        self.chart.selected.connect(self._select)
        self.chart.zoomed.connect(self._zoom)
        self.scale.currentIndexChanged.connect(self._rescale)
        self.printer.currentIndexChanged.connect(self._printer_changed)
        self.date.dateChanged.connect(self._date_changed)

    def _date_changed(self):
        self.follow_today = self.date.date() == QDate.currentDate()
        self.chart.cursor_at = self.data = None
        self.chart.start = 0
        self.refresh()

    def _today(self):
        self.chart.cursor_at = None
        self.date.setDate(QDate.currentDate())
        self._rescale()

    def refresh(self):
        today = QDate.currentDate()
        with QSignalBlocker(self.date):
            self.date.setMaximumDate(today)
            if self.follow_today:
                self.date.setDate(today)
        day = self.date.date().toPyDate()
        if not self.data or day != self.data.day:
            self.chart.marks, self.chart.bands, self.chart.gaps = (), (), ()
            self.chart.cursor_at = None
            self.chart.update()
            self.head.setText(tr("กำลังอ่านประวัติ…", "Loading history…"))
            self.details.clear()
        self.reader.request(load_day, day)

    def _failed(self, _error):
        self.data = None
        self.chart.marks, self.chart.bands, self.chart.gaps = (), (), ()
        self.chart.update()
        self.head.setText(tr("เปิดประวัติไม่ได้", "History unavailable"))
        self.hint.setText(tr("ตรวจสอบฐานข้อมูล ระบบจะลองอีกครั้ง", "Check the database. Retrying automatically."))
        self.details.clear()

    def _loaded(self, data):
        changed = self.data is None or self.data.devices != data.devices
        self.data = data
        if not changed:
            self._render()
            return
        with QSignalBlocker(self.printer):
            identity = self.printer.currentData()
            self.printer.clear()
            self.printer.addItem(tr("ทุกเครื่อง", "All printers"), None)
            names = list(data.devices.values())
            for key, name in data.devices.items():
                label = name if names.count(name) == 1 else f"{name} · {key[1] or key[0]+1}"
                self.printer.addItem(label, key)
            index = next((i for i in range(self.printer.count()) if self.printer.itemData(i) == identity), 0)
            self.printer.setCurrentIndex(index)
        self._render()

    def _printer_changed(self):
        self.chart.cursor_at = None
        self._render()

    def _move(self, direction):
        start = self.chart.start + direction * self.chart.span
        self.chart.cursor_at = None
        if 0 <= start < 1440:
            self.chart.start = start
            self._render()
        else:
            self.date.setDate(self.date.date().addDays(direction))
            self.chart.start = start % 1440

    def _zoom(self, minute):
        self.chart.cursor_at = minute
        self.scale.setCurrentIndex(2)
        self._rescale()

    def _rescale(self):
        now = datetime.now()
        focus = self.chart.cursor_at
        if focus is None:
            focus = now.hour * 60 + now.minute if self.follow_today else self.chart.start
        self.chart.span = self.scale.currentData()
        self.chart.start = int(focus // self.chart.span) * self.chart.span
        self._render()

    def _render(self):
        if self.data is None:
            return
        chart = self.chart
        chart.day, chart.bands = self.data.day, self.data.bands
        identity = self.printer.currentData()
        end = chart.start + chart.span
        chart.marks = tuple(m for m in self.data.marks if chart.start <= m.minute < end
                            and (identity is None or m.identity in (None, identity)))
        chart.gaps = tuple(g for g in self.data.gaps if g.start < end and g.end > chart.start
                           and (identity is None or g.identity == identity))
        self.head.setText(tr("แผนและผลการอ่าน", "Reading timeline") + f"   {_clock(chart.start)} – {_clock(end)}")
        self.next.setEnabled(not self.follow_today or end < 1440)
        self.hint.setText(tr("แถบแดง = ขาดอ่านหรือขาดบันทึก   ·   × = ไม่สำเร็จ   ·   เส้นประ = ตอนนี้   ·   คลิกดูรายละเอียด ดับเบิลคลิกเพื่อขยาย",
                             "Red = missing read or save   ·   × = failed   ·   Dashed line = now   ·   Click for details or double-click to zoom"))
        first = self.data.first_capture
        if first and chart.day <= first.date():
            self.hint.setText(self.hint.text() + "   ·   " + tr("เริ่มเก็บ SNMP และสถานะโปรแกรม ", "SNMP and app history started ")
                              + first.strftime("%d/%m/%Y %H:%M"))
        if self.data.incomplete:
            self.hint.setText(tr("หลักฐานบางรายการอ่านไม่ได้ · แสดงเฉพาะข้อมูลที่ตรวจสอบได้",
                                 "Some evidence could not be read. Showing verified data only."))
        self._select(chart.cursor_at)

    def _select(self, minute):
        chart = self.chart
        chart.cursor_at = minute
        chart.update()
        if minute is None:
            rows = list(reversed(chart.marks[-30:]))
        else:
            rows = chart.nearby(minute)
            rows.sort(key=lambda m: (m.lane != chart.selected_lane, abs(m.minute - minute)))
        gaps = (sorted(chart.gaps, key=lambda gap: gap.start, reverse=True)[:5] if minute is None
                else chart.gaps_at(minute, chart.selected_lane))
        lines = [_gap_detail(g, show_action=minute is not None) for g in gaps] + [_detail(m) for m in rows]
        if not lines:
            lines.append(tr("ไม่พบเหตุการณ์ที่บันทึกไว้ในช่วงนี้", "No events recorded in this interval"))
        if minute is not None:
            band = next((b for b in chart.bands if b.start <= minute < b.end), None)
            if band:
                plan = _clock(minute) + "   ·   " + _plan(band)
                lines.insert(len(gaps) or (1 if rows and chart.selected_lane != "plan" else 0), plan)
        content = "\n".join(lines)
        if self.details.toPlainText() != content:
            self.details.setPlainText(content)
