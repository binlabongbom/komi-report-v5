"""Small, dependency-free Thai/English UI localization layer.

The legacy desktop UI predates Qt translation catalogs and contains literal
Thai strings.  This module lets new code use ``tr(thai, english)`` while also
translating the existing widget tree, table headers and dynamic status rows.
Business data, printer names, IP addresses and counter keys are never changed.
"""

from __future__ import annotations

import re

from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDoubleSpinBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTabWidget,
    QWidget,
)

THAI = "th"
ENGLISH = "en"
_language = THAI
_ITEM_SOURCE_ROLE = int(Qt.ItemDataRole.UserRole) + 37
ITEM_TRANSLATABLE_ROLE = int(Qt.ItemDataRole.UserRole) + 38
_TRANSLATABLE_QT_WIDGET_TYPES = frozenset(
    {
        "QCheckBox",
        "QComboBox",
        "QDateEdit",
        "QDateTimeEdit",
        "QDoubleSpinBox",
        "QFrame",
        "QGroupBox",
        "QLabel",
        "QLineEdit",
        "QPlainTextEdit",
        "QProgressBar",
        "QPushButton",
        "QRadioButton",
        "QSpinBox",
        "QTableWidget",
        "QTabWidget",
        "QTextEdit",
        "QTimeEdit",
        "QChartView",
    }
)


def normalize_language(value: str | None) -> str:
    return ENGLISH if str(value or "").strip().lower().startswith("en") else THAI


def set_language(value: str | None) -> str:
    global _language
    _language = normalize_language(value)
    return _language


def get_language() -> str:
    return _language


def tr(thai: str, english: str) -> str:
    return english if _language == ENGLISH else thai


# Exact labels used throughout the six main workspaces and the setup wizard.
# Longer/dynamic messages are handled by the phrase replacements below.
_EN: dict[str, str] = {
    "14 วันล่าสุดในช่วงรายงาน · Print และ Copy ซ้อนยอด A4/A3": "Last 14 days of the report period · Print and Copy totals by A4 and A3",
    "14 วันล่าสุดในช่วงรายงาน · วันละหนึ่งแท่ง ซ้อน Color/B&W ของทุกเครื่อง": "Last 14 days of the report period · One bar per day, showing color and B&W pages across all printers",
    "A4 สีเข้ม · A3 สีอ่อน": "A4 in dark shades · A3 in light shades",
    "ยอดรายเครื่องในช่วงที่เลือก": "Totals per printer for the selected period",
    "บันทึกการเปิดโปรแกรม": "Save startup settings",
    "ฉันได้อ่านและรับทราบข้อมูลการลงทะเบียนเวอร์ชันปัจจุบัน": "I have read and acknowledge the current Registration Data Notice",
    "รับทราบข้อมูลการลงทะเบียนเวอร์ชันปัจจุบัน": "Acknowledge the current Registration Data Notice",
    "รายงานผ่านเว็บ": "Web reports",
    "การเข้าดูรายงาน": "Report access",
    "เชื่อมคอมพิวเตอร์เข้ากลุ่ม": "Connect computers to the group",
    "ล็อก Web Report ด้วยรหัสผ่าน": "Require a password for Web Report",
    "รายละเอียดการเข้าร่วมกลุ่ม": "About joining a group",
    "เปิดบันทึก Web Report": "Open Web Report log",
    "พอร์ต": "Port",
    "ค่าเริ่มต้น 3083 · เปลี่ยนเมื่อพอร์ตถูกใช้งาน": "Default 3083 · change if the port is occupied",
    "สมาชิกคอมพิวเตอร์และสถานะการอ่าน": "Computer members and reader roles",
    "บทบาทที่ระบบเลือกล่าสุด · เวลาเชื่อมต่อแยกจากเวลาข้อมูลที่อ่านหรือยืนยันรับแล้ว": "Last selected roles · Connection time is separate from saved reading / acknowledged data time",
    "ยังโหลดสถานะสมาชิกไม่สำเร็จ": "Member status could not be loaded",
    "คอมพิวเตอร์": "Computer",
    "บทบาท": "Role",
    "เครื่องพิมพ์\nที่อ่าน / รับ": "Printers\nread / received",
    "เชื่อมต่อสำเร็จ\nล่าสุด": "Last successful\nconnection",
    "รอบถัดไปตาม Timer": "Next scheduled reading",
    "ไม่บังคับอ่านเพิ่ม": "No extra reading required",
    "ตรวจ Cache ของวันก่อน": "Check the previous day’s cache",
    "แพ็ก 1 Daily Record / เครื่อง แล้วลบ Cache เมื่อ commit สำเร็จ": "Save one daily record per printer and clear its cache after commit",
    "เกิดเมื่อโปรแกรมทำงานและตรวจพบว่าเปลี่ยนวัน": "Runs when the application detects a new day",
    "ไม่ได้ตั้งเวลาอ่าน": "No readings scheduled",
    "เก็บผลอ่านล่าสุด": "Keep the latest reading",
    "บันทึกยอดที่ตรวจสอบได้เมื่ออ่านสำเร็จ": "Save verified totals after a successful reading",
    "ตรวจ Web ตามรอบ SNMP": "Check Web on the SNMP schedule",
    "บันทึกการเข้าถึงรายงานผ่านเว็บ": "Save web report access",
    "ดูรายงานในเบราว์เซอร์": "View report in browser",
    "ให้คอมอื่นในเครือข่ายดูรายงานผ่านเว็บ": "Allow other computers on this network to view reports",
    "Legacy · ค่าที่อ่านจากเครื่อง": "Legacy · Printer readings",
    "โหลดรายงานอีกครั้ง": "Reload saved report",
    "อ่านจากเครื่อง": "Read from printers",
    "เลือกตัวนับบนหน้าภาพรวม": "Choose overview counters",
    "คิดราคาตามจำนวนหน้าหลังหักกระดาษเสีย": "Price by pages after waste adjustment",
    "หักส่วนลดและปัดจำนวนหน้าแยกตามประเภทต่อเครื่องต่อวัน แล้วคูณราคา": "Discount and round pages by category, printer and day before pricing.",
    "ลดจำนวนหน้าที่คิดเงินแยกตามประเภทต่อเครื่องต่อวัน แล้วปัดเป็นจำนวนเต็มก่อนคูณราคา เช่น 1 หน้า × 2 บาท ที่ 2% คิด 2.00 บาท": "Billable pages are reduced per category, printer and day, then rounded before pricing. One page at THB 2 with 2% waste costs THB 2.00.",
    "รหัสข้อผิดพลาด": "Error codes",
    "บันทึกระยะเวลา": "Save retention",
    "เทียบค่าที่เครื่องพิมพ์ส่งมากับช่องในฐานข้อมูล ปรับการจับคู่แยกตามหมายเลขเครื่องได้": "Compare printer counters with database fields and adjust the mapping for each serial number.",
    "เปิดหน้าจับคู่ค่ามิเตอร์": "Open counter mapping",
    "ตรวจสอบรายการที่จะลบก่อนยืนยัน โปรแกรมจะสำรองข้อมูลที่เกี่ยวข้องก่อนดำเนินการ": "Review what will be removed before confirming. The app backs up the affected data first.",
    "คืนค่าการตั้งค่าทั่วไป": "Restore general settings",
    "คืนชื่อเครื่อง ราคา และวันตัดรอบเป็นค่าเริ่มต้น เก็บประวัติการใช้งานไว้": "Reset printer names, prices and the billing day. Usage history is preserved.",
    "คืนค่าทั่วไป": "Reset settings",
    "คืนค่าการจับคู่มิเตอร์": "Reset counter mapping",
    "สำรองและลบโปรไฟล์ Parser ที่ปรับแต่งไว้ เก็บฐานข้อมูลเดิมไว้": "Back up and remove custom parser profiles. Keep the database intact.",
    "ล้างเฉพาะประวัติการใช้งาน": "Clear usage history only",
    "ลบค่าที่อ่าน รายงานรอบบิล และประวัติการตั้งค่า เก็บเครื่องพิมพ์ ราคา และการลงทะเบียนไว้": "Remove readings, billing reports and settings history. Keep printers, prices and registration.",
    "ล้างประวัติ": "Clear history",
    "จัดเก็บข้อมูลเก่า": "Archive records",
    "หยุดหลังจบชุดนี้": "Stop after batch",
    "เติมรายงานจากประวัติที่จัดเก็บแล้ว": "Fill reports from archived history",
    "เมื่อโปรแกรมว่าง ระบบจะแยกประวัติที่เกิน 12 เดือนตามปี คุณยังดูรายงานรายเดือนและเปิดประวัติเก่าได้": "When idle, the app archives records older than 12 months by year. Monthly reports and older details remain available.",
    "เก็บโฟลเดอร์ archives ไว้คู่กับไฟล์สำรองฐานข้อมูล": "Keep the archives folder with the database backup.",
    "อ่านประวัติที่จัดเก็บไว้เพื่อเติมรายงานที่ขาด โดยคงยอดที่ปิดแล้วและหลักฐานเดิม": "Use archived history to fill gaps in reports while retaining closed totals and original records.",
    "มิเตอร์เริ่มต้น": "Initial meter",
    "ลองโหลดอีกครั้ง": "Retry loading",
    "กำลังโหลดภาพรวม…": "Loading overview…",
    "โหลดภาพรวมไม่สำเร็จ · กดรีเฟรชเพื่อลองใหม่": "Overview could not be loaded. Refresh to retry.",
    "ตรวจจำนวนใหม่": "Refresh counts",
    "เปิดส่วนนี้เพื่อตรวจจำนวนข้อมูลเก่า": "Open this section to count older records.",
    "กำลังตรวจจำนวนข้อมูลเก่า…": "Counting older records…",
    "อ่านรายการ Archive ไม่สำเร็จ · กดตรวจจำนวนใหม่เพื่อลองอีกครั้ง": "Archive metadata is unavailable. Refresh counts to retry.",
    "เปิดหน้านี้เพื่อตรวจสอบรอบบิล": "Open this page to check billing history",
    "กำลังตรวจสอบรอบบิล…": "Checking billing history…",
    "โหลดไม่สำเร็จ · กด Refresh เพื่อลองใหม่": "Load failed · Select Refresh to retry",
    "ตรวจสถานะ Web ไม่สำเร็จ · กำลังรอลองใหม่": "Could not check Web status · Waiting to retry",
    "ภาษา": "Language",
    "ภาษา / Language": "Language / ภาษา",
    "ไทย": "Thai",
    "อังกฤษ": "English",
    "ภาพรวม": "Overview",
    "อุปกรณ์": "Devices",
    "นำเข้า": "Import",
    "รายงาน": "Reports",
    "การใช้งาน": "Usage",
    "ค่าที่อ่านจากเครื่อง": "Printer readings",
    "แนวโน้มการพิมพ์และถ่ายเอกสาร": "Print / Copy timeline",
    "14 วันล่าสุดในช่วงรายงาน · เปรียบเทียบยอดพิมพ์และถ่ายเอกสาร A4/A3": "Last 14 days in the selected period · A4/A3 print and copy totals",
    "พิมพ์ / ถ่ายเอกสาร / สแกน": "Print / Copy / Scan",
    "ผู้ใช้และบัญชีที่ใช้งานสูงสุด": "Top users and accounts",
    "ยอดจากการยืนยันตัวผู้ใช้หรือบัญชีงานพิมพ์": "Usage from user authentication or print account tracking",
    "ผู้ใช้ / บัญชี": "User / Account",
    "รหัสผู้ใช้ / บัญชี": "User ID / Account ID",
    "เครื่องพิมพ์ที่ใช้งานสูงสุด": "Top printers",
    "สรุปยอดตามเครื่องจริง ไม่รวมซ้ำจากชื่อคิว": "Totals by physical printer, without counting separate queue names twice",
    "พิมพ์": "Print",
    "ถ่ายเอกสาร": "Copy",
    "สแกน": "Scan",
    "14 วันล่าสุดในช่วงรายงาน · เปรียบเทียบยอดสีและขาวดำของทุกเครื่อง": "Last 14 days in the selected period · Color and B&W totals for all printers",
    "บันทึกการซิงก์": "Sync Log",
    "ตั้งค่า": "Settings",
    "คู่มือ": "Manual",
    "ตั้งค่าการใช้งาน": "Settings",
    "ถ้าระบบทำงานปกติ คุณไม่จำเป็นต้องเปลี่ยนค่าใด": "If the system is working normally, you do not need to change anything.",
    "เปลี่ยน": "Change",
    "จัดเวลา": "Schedule",
    "จัดการ": "Manage",
    "แก้ปัญหา": "Troubleshoot",
    "ปิด": "Close",
    "ข้อมูลที่ใช้ในรายงาน": "Report data",
    "การลงทะเบียนและความเป็นส่วนตัว": "Registration & privacy",
    "โหมดการลงทะเบียน": "Registration mode",
    "ออนไลน์ · ลงทะเบียนอัตโนมัติ": "Online · automatic registration",
    "ออฟไลน์ · ใช้ไฟล์ License": "Offline · use a license file",
    "เลือกรับบริการแบบออนไลน์": "Use Online Registration",
    "เลือกใช้งานแบบ Offline License": "Use an Offline License",
    "ออนไลน์จะส่งสถานะและ Total Meter รวมตามประกาศข้อมูล โดยไม่ให้กรอก API Key": "Online mode sends status and aggregate Total Meter under the Data Notice. No API key is required.",
    "Offline License ไม่ส่ง Registration, Status หรือ Meter ไปยัง Host": "Offline License sends no Registration, Status, or Meter telemetry to the Host.",
    "<b>ขอบเขตข้อมูลที่ปลอดภัย:</b> ส่ง Serial Number, Model, สถานะเลือกใช้, Status และ Aggregate Total Meter เท่านั้น · ไม่ส่ง IP, MAC, hostname, Credential, Counter รายละเอียด, ผู้ใช้, เอกสาร หรือ Log": "<b>Safe data boundary:</b> Only serial number, model, selection status, Status, and aggregate Total Meter are sent. IP, MAC, hostname, credentials, detailed counters, users, documents, and logs are never sent.",
    "รอลงทะเบียน": "Pending registration",
    "ต้องลงทะเบียน": "Registration required",
    "ลงทะเบียนแล้ว": "Registered",
    "<b>ขอบเขตข้อมูลที่ปลอดภัย:</b> Registration ส่ง Serial Number, Model และสถานะเลือกใช้ตาม ประกาศข้อมูลการลงทะเบียน; Online ส่งเฉพาะ Status และ Aggregate Total Meter · ไม่ส่ง IP, MAC, hostname, Credential, Counter รายละเอียด, ผู้ใช้, เอกสาร หรือ Log": "<b>Privacy boundary:</b> Registration sends serial number, model, and selection state under the Registration Data Notice. Online mode sends only Status and aggregate Total Meter. It does not send IP, MAC, hostname, credentials, detailed counters, users, documents, or logs.",
    "สร้างไฟล์คำขอ…": "Export request…",
    "นำเข้า License…": "Import license…",
    "สร้างคำขอ Offline License": "Export Offline License request",
    "นำเข้าไฟล์ Offline License": "Import Offline License file",
    "รายละเอียดสำหรับ Support": "Support details",
    "แสดงหรือซ่อนรายละเอียดการลงทะเบียนสำหรับ Support": "Show or hide Registration support details",
    "ยังไม่แสดงรายละเอียดทางเทคนิค": "Technical details are hidden",
    "กำลังตรวจสอบสถานะ…": "Checking status…",
    "ลองส่งอีกครั้ง": "Retry",
    "สถานะการลงทะเบียนโปรแกรม": "Application registration status",
    "ลองส่งข้อมูลลงทะเบียนอีกครั้ง": "Retry registration delivery",
    "บันทึกรอบบิลและตรวจสอบ": "Save and verify billing",
    "บันทึกเวลาและตรวจสอบ": "Save and verify schedule",
    "บันทึกและตรวจสอบ LAN": "Save and verify LAN access",
    "มีผลทันที": "Takes effect immediately",
    "การเปลี่ยนรหัสมีผลทันที": "Changing the access code takes effect immediately",
    "คัดลอกที่อยู่ LAN": "Copy LAN address",
    "ช่วยเหลือและตรวจสอบปัญหา": "Help and troubleshooting",
    "พบปัญหาอะไร": "What problem do you see?",
    "ข้อมูลไม่อัปเดต": "Data is not updating",
    "ยอดไม่ตรง": "Totals do not match",
    "เปิด Web ไม่ได้": "Cannot open Web Report",
    "การเปลี่ยนแปลงมีผลกับรายการใหม่เท่านั้น และไม่แก้ยอดย้อนหลัง": "Changes affect new records only and do not rewrite past totals.",
    "เลือกเฉพาะสิ่งที่ต้องการเปลี่ยน ระบบจะใช้ค่าที่แนะนำให้หากไม่แน่ใจ": "Change only what you need. Recommended values are used when you are unsure.",
    "ต้องเพิ่มเครื่องพิมพ์": "Add a printer",
    "อ่านข้อมูลอัตโนมัติ": "Automatic readings",
    "การอ่านข้อมูลอัตโนมัติ": "Automatic readings",
    "เปิดใช้งาน": "Enabled",
    "ปิดอยู่": "Disabled",
    "● ปิดอยู่ · Web service ปิดอยู่": "● Disabled · Web service is stopped",
    "Web service พร้อมใช้งาน": "Web service is ready",
    "Web service ปิดอยู่": "Web service is stopped",
    "กำลังเตรียม Web runtime หรือรอ service พร้อม": "Preparing the Web runtime or waiting for the service",
    "Web service เริ่มไม่สำเร็จ · เปิด Log เพื่อดูรายละเอียด": "Web service could not start · Open the log for details",
    "บันทึกรหัสแล้ว แต่ Web service เปิดจากโปรแกรมอื่น กรุณาปิดและเปิดใหม่": "Access code saved, but the Web service is running outside this app. Stop and restart it.",
    "เครื่องพิมพ์และราคา": "Printers & pricing",
    "เพิ่มหรือเปลี่ยนเครื่องพิมพ์ ตั้งชื่อที่จำง่าย และแก้ราคาต่อหน้าได้จากหน้าติดตั้งเดิม": "Add or replace printers, use clear names, and update per-page pricing through the setup flow.",
    "กำหนดวันที่ปิดรอบและส่วนลดกระดาษเสีย การเปลี่ยนแปลงมีผลกับรายการใหม่เท่านั้น": "Set the billing-cycle end day and waste-paper discount. Changes affect new records only.",
    "ถ้าเดือนไม่มีวันที่เลือก ระบบใช้วันสุดท้ายของเดือน": "Shorter months use their final day.",
    "หักออกจากยอดค่าใช้จ่ายก่อนสรุปรอบบิล": "Deducted from cost before the billing cycle is summarized.",
    "โปรแกรมจะอ่านข้อมูลเครื่องพิมพ์ตามเวลาที่กำหนด แม้ปิดหน้าต่างไว้ใน System Tray": "The application reads printer data on schedule while its window is closed to the System Tray.",
    "รายงานผ่านเว็บและ Database": "Web reports & database",
    "เปิดรายงานจากเครื่องอื่นในเครือข่ายเดียวกัน และตรวจตำแหน่งที่เก็บข้อมูลของโปรแกรม": "Open reports from another computer on the same LAN and check where application data is stored.",
    "รายงานจากเครื่องอื่นใน LAN": "Reports on other LAN computers",
    "การตั้งค่าเครือข่าย": "Network settings",
    "อนุญาตให้เครื่องอื่นในเครือข่ายเดียวกันเปิดดูรายงานผ่าน Web ส่วนเครื่องนี้ใช้แอป Desktop ตามปกติ": "Allow other computers on the same LAN to view Web reports. Continue using the Desktop app on this computer.",
    "อนุญาตให้เครื่องอื่นใน LAN เปิดดูรายงาน": "Allow other LAN computers to view reports",
    "เปิดรายงานผ่าน Web สำหรับเครื่องอื่นใน LAN": "Enable Web reports for other LAN computers",
    "ที่อยู่ Web Report สำหรับเครื่องอื่นใน LAN": "Web Report address for other LAN computers",
    "ข้อมูลสำหรับเจ้าหน้าที่": "Staff information",
    "ใช้เมื่อต้องตรวจสอบเหตุขัดข้องหรือข้อมูลรอบบิล ผู้ใช้งานทั่วไปไม่จำเป็นต้องเปิดส่วนนี้": "Use this only to troubleshoot readings or billing-cycle data. General users do not need this section.",
    "ซ่อนข้อมูลทางเทคนิคไว้เพื่อลดความสับสน ผู้ใช้งานทั่วไปไม่จำเป็นต้องเปิดส่วนนี้": "Technical information stays hidden to reduce confusion. General users do not need this section.",
    "แสดงข้อมูลสำหรับเจ้าหน้าที่": "Show staff information",
    "ซ่อนข้อมูลสำหรับเจ้าหน้าที่": "Hide staff information",
    "แสดงหรือซ่อนข้อมูลสำหรับเจ้าหน้าที่": "Show or hide staff information",
    "คำเตือน: รายละเอียดบางรายการมีผลต่อฐานข้อมูลและประวัติการใช้งาน โปรดอ่านข้อความยืนยันก่อนดำเนินการ": "Warning: some actions affect the database and usage history. Read the confirmation before continuing.",
    "สถานะการตั้งค่า": "Settings status",
    "รายชื่อเครื่องพิมพ์ที่ใช้งาน": "Configured printers",
    "วันสิ้นสุดรอบบิล": "Billing cycle end day",
    "วันตัดรอบบิล": "Billing-cycle end day",
    "ส่วนลดกระดาษเสีย": "Waste-paper discount",
    "สรุปเวลาการอ่านข้อมูลอัตโนมัติ": "Automatic reading schedule summary",
    "แสดงหรือซ่อนการตั้งเวลาแบบละเอียด": "Show or hide the custom reading schedule",
    "ตารางเวลาการอ่านข้อมูลแบบละเอียด": "Custom reading schedule table",
    "เปิดรายงานผ่านเว็บสำหรับเครือข่ายภายใน": "Enable Web reports on the local network",
    "ตำแหน่งฐานข้อมูลที่กำลังใช้งาน": "Current database location",
    "คำเตือนสำหรับเครื่องมือเจ้าหน้าที่": "Warning for staff tools",
    "รายการ Billing Audit": "Billing Audit records",
    "กลับไปหน้าการตั้งค่าหลัก": "Back to main Settings",
    "ตารางค่าเริ่มต้นใหม่พร้อมบันทึก": "New default schedule ready to save",
    "เลือกข้อมูลที่แสดงในรายงาน": "Choose report data",
    "เปิดโปรแกรมอัตโนมัติเมื่อเข้าสู่ระบบ": "Start automatically at sign-in",
    "เปิดโปรแกรมอัตโนมัติ": "Automatic startup",
    "กำหนดให้ KOMI Report เริ่มทำงานเมื่อผู้ใช้เข้าสู่ระบบปฏิบัติการ": "Start KOMI Report when the user signs in to the operating system.",
    "บันทึก Auto-start": "Save auto-start",
    "จัดการ Database, Backup, Auto-start, Log, Parser Mapping และรายงานผ่าน LAN · รายการที่ลบหรือรีเซ็ตข้อมูลจะสำรองข้อมูลและขอยืนยันก่อนเสมอ": "Manage the database, backups, auto-start, logs, Parser Mapping, and LAN reports. Destructive actions always create a backup and ask for confirmation.",
    "การเปลี่ยน Path หรือนำ Backup กลับมาใช้ จะสร้างสำเนาที่ตรวจสอบแล้ว และมีผลเมื่อเปิดโปรแกรมครั้งถัดไป ฐานข้อมูลที่กำลังใช้จะไม่ถูกทับ": "Changing the path or restoring a backup creates a verified copy and takes effect the next time the app starts. The active database is never overwritten.",
    "เปลี่ยน Path": "Change path",
    "ตรวจสอบ Database": "Check database",
    "สำรอง Database": "Back up database",
    "นำ Backup กลับมาใช้": "Restore backup",
    "🧩  ตรวจสอบ Parser Mapping": "🧩  Inspect Parser Mapping",
    "ดูข้อมูล Raw จากเครื่องแต่ละ Slot เทียบกับช่องที่จะบันทึกใน Database และแก้ Mapping เฉพาะ Serial Number ได้": "Compare each Slot's raw counters with the database fields and edit mappings for a specific serial number.",
    "🔎  ตรวจสอบ Parser Mapping": "🔎  Inspect Parser Mapping",
    "⚙️  โปรแกรม Log และการบำรุงรักษา": "⚙️  App behavior, logs & maintenance",
    "เมื่อกดปิดหน้าต่าง ให้โปรแกรมทำงานต่อใน System Tray": "Keep the app running in the System Tray when the window is closed",
    "ยกเลิกตัวเลือกนี้ หากต้องการให้ปุ่มปิดหน้าต่างหยุดโปรแกรมจริง": "Clear this option if closing the window should fully exit the application.",
    "ปิดหน้าต่างแล้วทำงานต่อใน System Tray": "Closing the window keeps the app running in the System Tray",
    "ปิดหน้าต่างแล้วหยุดโปรแกรม": "Closing the window exits the application",
    "เก็บ Log ย้อนหลัง": "Retain logs for",
    " วัน": " days",
    "บันทึกการทำงานของโปรแกรม": "Save app behavior",
    "เปิดโฟลเดอร์ Log": "Open log folder",
    "ส่งออก Log สำหรับ Support": "Export support logs",
    "ล้าง Log เก่า": "Clear old logs",
    "ล้างไฟล์ชั่วคราว": "Clear temporary files",
    "ยืนยัน": "Confirm",
    "ปรับเวลาแบบละเอียด": "Edit detailed schedule",
    "อนุญาตให้เครื่องอื่นใน LAN เปิดรายงานผ่าน Web": "Allow other computers on the LAN to open Web reports",
    "เปิด Web Report อัตโนมัติพร้อม KOMI Report": "Start Web Report automatically with KOMI Report",
    "เปิด Web Report อัตโนมัติเมื่อเปิดโปรแกรม": "Start Web Report automatically when the app opens",
    "ตั้งรหัสเข้า Web Report": "Set Web Report access code",
    "รหัสสำหรับเครื่องอื่นใน LAN": "Access code for other LAN computers",
    "ผู้ใช้ที่เปิด Web Report จากเครื่องอื่นต้องใช้รหัสนี้ เมื่อเปลี่ยนแล้วทุกเครื่องจะต้องเข้าสู่ระบบใหม่": "Users opening Web Report from another computer need this code. Changing it signs every computer out.",
    "รหัสใหม่": "New access code",
    "ยืนยันรหัส": "Confirm access code",
    "อย่างน้อย 12 ตัวอักษร": "At least 12 characters",
    "รหัส Web ต้องยาวอย่างน้อย 12 ตัวอักษร": "The Web access code must contain at least 12 characters",
    "รหัส Web ต้องไม่เกิน 128 ตัวอักษร": "The Web access code must not exceed 128 characters",
    "กรอกรหัสเดิมอีกครั้ง": "Enter the same code again",
    "รหัส Web ใหม่": "New Web access code",
    "ยืนยันรหัส Web ใหม่": "Confirm new Web access code",
    "แสดงรหัสที่กำลังกรอก": "Show the code being entered",
    "บันทึกรหัสใหม่": "Save new code",
    "รหัสเข้า Web Report": "Web Report access code",
    "สถานะรหัสเข้า Web Report": "Web Report access-code status",
    "เปลี่ยนรหัส Web": "Change Web access code",
    "ตั้งรหัส Web": "Set Web access code",
    "ตั้งหรือเปลี่ยนรหัสเข้า Web Report": "Set or change the Web Report access code",
    "ยังไม่ได้ตั้งรหัส · เครื่องอื่นใน LAN จะยังเข้าสู่ระบบไม่ได้": "Access code not set · Other LAN computers cannot sign in yet",
    "รหัสใหม่และช่องยืนยันไม่ตรงกัน": "The new code and confirmation do not match",
    "เปลี่ยนรหัส Web ไม่สำเร็จ": "Could not change the Web access code",
    "บันทึกรหัสแล้ว": "Access code saved",
    "บันทึกรหัสใหม่แล้ว แต่ Web service เปิดจาก Shortcut แยก กรุณาปิด Web service เดิมและเปิดใหม่ก่อนใช้งาน": "The new code was saved, but Web Report was started from a separate shortcut. Stop and restart that Web service before signing in.",
    "เปลี่ยนรหัส Web แล้ว": "Web access code changed",
    "เครื่องอื่นใน LAN ต้องเข้าสู่ระบบใหม่ด้วยรหัสที่เพิ่งตั้ง": "Other LAN computers must sign in again with the new code.",
    "เปิดหน้า Web": "Open Web reports",
    "สร้าง Shortcut ใหม่": "Create shortcut",
    "สถานะและประวัติการอ่าน": "Reading status & history",
    "สถานะการอ่าน": "Reading status",
    "ตั้งเวลาอ่านข้อมูล": "Configure reading schedule",
    "ตรวจสอบรอบบิล": "Review billing cycle",
    "เครื่องมือขั้นสูง": "Advanced tools",
    "แก้ไขเครื่องพิมพ์และราคา": "Edit printers and pricing",
    "ใช้สำหรับตรวจสอบเมื่อข้อมูลไม่อัปเดต ผู้ใช้งานทั่วไปไม่จำเป็นต้องเปิดหน้านี้": "Use this when readings are not updating. General users do not need this page.",
    "เช็กว่าเครื่องใดอ่าน Meter สำเร็จ มีอะไรต้องทำหรือไม่ แล้วค่อยเปิดรายละเอียดเมื่อจำเป็น · Live Log เก็บเฉพาะรอบที่เปิดโปรแกรมนี้ สูงสุด 5,000 เหตุการณ์": "Check which printers were read successfully and whether action is needed. Open technical details only when necessary. The live log keeps up to 5,000 events from this session.",
    "ยังไม่มีเครื่องที่เปิดใช้งาน · ไปที่ตั้งค่าเพื่อเพิ่มเครื่องพิมพ์": "No active printers. Return to Settings to add one.",
    "รอรอบแรก": "Waiting for first reading",
    "ยังไม่มีการอ่าน Web Meter ที่สำเร็จในรอบนี้": "No successful Web Meter reading in this session",
    "รอ Scheduler เริ่มรอบแรก หรือกดอ่านข้อมูลตอนนี้": "Waiting for the first scheduler cycle, or select Read now",
    "← กลับไปการตั้งค่า": "← Back to Settings",
    "ไปตั้งค่ารอบซิงก์": "Open reading schedule",
    "สถานะการซิงก์": "Reading status",
    "ประวัติการอ่าน": "Reading history",
    "การทำงานอัตโนมัติ": "Automation",
    "ทั่วไป": "General",
    "ขั้นสูง": "Advanced",
    "สถานะและประวัติ": "Status and history",
    "ถ้าข้อมูลไม่อัปเดต ให้เปิด Settings → สถานะและประวัติ": "If data is not updating, open Settings → Status and history",
    "หมวดการตั้งค่า": "Settings sections",
    "จัดการเครื่องพิมพ์ รอบบิล การอ่านข้อมูล และการทำงานของโปรแกรม": "Manage printers, billing, reading schedules and program settings",
    "กรุณาบันทึกหรือยกเลิกการแก้ไขก่อนเปลี่ยนแท็บ": "Save or cancel your changes before switching tabs.",
    "ดูหลักฐานและรายการที่ระบบพักไว้เพื่อตรวจสอบ โดยไม่เปลี่ยนยอดย้อนหลังอัตโนมัติ": "Review evidence and held records without automatically changing historical totals.",
    "Ledger เป็น append-only: Hold จะไม่ถูกคิดเงิน และการแก้ยอดจะเพิ่ม Reversal + Replacement โดยไม่แก้หรือลบรายการเดิม · ดับเบิลคลิกแถวเพื่อดูหลักฐานครบ": "The Ledger is append-only. Held records are not billed, and corrections add a Reversal and Replacement without editing or deleting the original. Double-click a row to review its evidence.",
    "มีผลต่อยอด": "Effective",
    "Hold รอตรวจ": "Hold for review",
    "Reversal ยังไม่ครบคู่": "Unpaired reversal",
    "รายการแก้ไขทั้งหมด": "All corrections",
    "Event / ผล": "Event / result",
    "สุทธิ": "Net",
    "เชื่อมโยง Ledger": "Linked Ledger",
    "เหตุผล": "Reason",
    "บันทึกเมื่อ": "Recorded at",
    "คำเตือน: การรีเซ็ตหรือปรับ Parser อาจเปลี่ยนผลการอ่านข้อมูล กรุณาตรวจข้อความยืนยันทุกครั้ง": "Warning: resetting data or changing the parser can affect readings. Review every confirmation before continuing.",
    "ลำดับที่": "No.",
    "รายการ": "Item",
    "ค่าเก่า": "Previous value",
    "ค่าใหม่": "New value",
    "วัน/เวลา": "Date/time",
    "คัดลอก": "Copy",
    "ทุกเครื่อง": "All printers",
    "ทุกขั้นตอน": "All stages",
    "ตรวจสถานะ (SNMP)": "Status check (SNMP)",
    "อ่าน Meter (Web)": "Meter reading (Web)",
    "เก็บข้อมูล (RAM / DB)": "Store data (RAM / DB)",
    "ผลอ่านร่วม (Sync)": "Shared readings (Sync)",
    "อ่านโดย": "Read by",
    "คอมที่ทำรายการ": "Event computer",
    "แสดงผล Web ที่บันทึกไว้ในกลุ่ม": "Display saved group Web reading",
    "กฎระบบ": "System rules",
    "เวลา": "Time",
    "ผลลัพธ์": "Result",
    "ข้อมูลที่อ่านวันนี้พักอยู่ใน Cache ก่อนปิดเป็น Daily Record เมื่อเปลี่ยนวัน · รายละเอียด raw อยู่ในคอลัมน์ด้านขวาเพื่อใช้ตรวจสอบ": "Today's readings stay in the Cache until they are closed into a Daily Record after the date changes. Raw details are available in the right-hand columns for staff review.",
    "รีเฟรชข้อมูลวันนี้": "Refresh today's data",
    "เครื่อง / IP": "Printer / IP",
    "แผนการอ่านข้อมูลวันนี้": "Today's reading schedule",
    "ช่วงเริ่มงาน": "Start-of-day window",
    "ช่วงเลิกงาน": "End-of-day window",
    "รายละเอียดทางเทคนิค": "Technical details",
    "กฎที่ใช้อยู่จริงสำหรับ Scheduler, Web Meter, Cache และการปิดข้อมูลรายวัน": "Current rules for the scheduler, Web Meter, Cache, and daily close.",
    "แสดงตารางรายละเอียดตามช่วงเวลา": "Show schedule details",
    "ขั้นตอน": "Stage",
    "ค่าปัจจุบัน": "Current value",
    "เงื่อนไข / ผลลัพธ์": "Condition / result",
    "ยังไม่มีเครื่องที่เปิดใช้งาน": "No active printers",
    "ค้นหาเหตุผล, counter หรือข้อความในเหตุการณ์...": "Search reasons, counters, or event messages...",
    "คลิกเหตุการณ์เพื่อดู Stage, endpoint และรายละเอียดเชิงเทคนิค": "Activate an event to view its stage, endpoint, and technical details.",
    "ค้นหา User / Account / เครื่อง": "Search users, accounts, or printers",
    "ค้นหา ID, เครื่อง, Serial, เหตุผล, hash หรือวันที่ แล้วกด Enter": "Search by ID, printer, serial number, reason, hash, or date, then press Enter",
    "🔍  ค้นหาชื่อ...": "🔍  Search by name...",
    "ไม่พบ OS registration · เลือก checkbox แล้วกดบันทึกเพื่อเปิดใช้งาน": "No OS registration found. Select the checkbox and save to enable it.",
    "ตรวจ OS registration ไม่ได้ · checkbox แสดงค่าที่บันทึกไว้": "OS registration could not be checked. The checkbox shows the saved setting.",
    "● พร้อมใช้งาน (เปิดจากภายนอก) · Web service พร้อมใช้งาน": "● Ready for LAN access · Web service is running",
    "● พร้อมใช้งานเฉพาะเครื่องนี้ · Web service พร้อมใช้งาน": "● Ready on this computer only · Web service is running",
    "ยังไม่มีการแก้ไข": "No unsaved changes",
    "มีการแก้ไขที่ยังไม่ได้บันทึก": "Changes have not been saved",
    "ซ่อนการตั้งเวลาแบบละเอียด": "Hide custom schedule",
    "ภาพรวมการใช้งานจากเครื่องพิมพ์ทั้งหมด": "Usage overview for all printers",
    "ยังไม่มีเวลาซิงก์ล่าสุด": "No recent reading time",
    "ช่วงรายงาน": "Report period",
    "วันที่เริ่มต้น": "Start date",
    "วันที่สิ้นสุด": "End date",
    "ตัวเลขทั้งหมดในแท็บนี้ใช้ช่วงเวลาเดียวกัน": "All figures in this tab use the same date range.",
    "ช่วงรายงานที่เลือก": "Selected report period",
    "มุมมอง": "View",
    "Meter เริ่มต้น": "Opening meter",
    "ค่า Meter ครั้งแรกที่บันทึกไว้ ใช้เป็นข้อมูลอ้างอิงเท่านั้น ไม่รวมในยอดใช้งาน กราฟ หรือค่าใช้จ่าย": "The first recorded meter is for reference only and is excluded from usage, charts, and cost.",
    "Timeline รวมตาม Slot · ประวัติ V4.6 ต่อกับ V5 โดยไม่คำนวณ Meter ข้ามการเปลี่ยนเครื่อง และไม่คิดค่าใช้จ่ายย้อนหลัง": "Timeline continuity follows each Slot · V4.6 history continues into V5 without calculating meters across printer replacement or applying historical cost",
    "ตามเครื่อง": "By printer",
    "ค่าใช้จ่ายโดยประมาณ": "Estimated cost",
    "แสดงรายวันเมื่อมี Daily record": "Shown by day when daily records are available",
    "Color, B&W และ Scan": "Color, B&W & Scan",
    "สัดส่วนยอดในช่วงที่เลือก": "Breakdown for the selected period",
    "ยอดจาก User Authentication / Account Track": "Usage from User Authentication / Account Track",
    "ผู้ใช้ที่มีข้อมูล": "Users with data",
    "คน": "users",
    "เฉลี่ยต่อผู้ใช้": "Average per user",
    "ผู้ใช้สูงสุด": "Highest user",
    "เลือกผู้ใช้จากตารางเพื่อกรองกราฟ": "Select a user in the table to filter the charts",
    "ล้างตัวกรอง": "Clear filter",
    "เรียงตามยอดใช้งานในช่วงที่เลือก": "Ranked by usage in the selected period",
    "กดผู้ใช้เพื่อดูการกระจายตามเครื่อง": "Select a user to see usage by printer",
    "ข้อมูล RAM ใช้เพื่อวิเคราะห์การกระจาย ไม่ใช้คำนวณค่าใช้จ่าย": "RAM data is used for distribution analysis, not cost calculation",
    "ยอดช่วงนี้": "Usage in period",
    "เครื่องที่ใช้": "Printers used",
    "ยอดตาม Physical identity ของเครื่อง": "Usage by physical printer identity",
    "เครื่องที่มีการใช้งาน": "Printers with usage",
    "พิมพ์ / ถ่ายเอกสาร": "Print / Copy",
    "กราฟเปรียบเทียบเครื่องพิมพ์ทุกเครื่องพร้อมกัน · คลิกแถวด้านล่างเพื่อดู Meter detail": "Charts compare all printers at once · select a row below to view Meter detail",
    "เปรียบเทียบยอดรายวันของทุกเครื่อง": "Compare daily usage for every printer",
    "แยก Color/B&W รายเครื่อง · ไม่รวม Scan": "Color/B&W by printer · Scan excluded",
    "คลิกชื่อเครื่องเพื่อดูรายละเอียด โดยกราฟยังแสดงทุกเครื่อง": "Select a printer for details; charts continue to show every printer",
    "ควรตรวจสอบ": "Needs review",
    "ค่าล่าสุดสำหรับเครื่องที่เลือก": "Latest values for the selected printer",
    "สำเร็จล่าสุด": "Last successful reading",
    "ยอดในช่วงนี้": "Usage in period",
    "ส่งออก Excel": "Export Excel",
    "ส่งออกรายงานเป็นไฟล์ Excel": "Export the report to Excel",
    "รีเฟรชข้อมูลรายงาน": "Refresh report data",
    "วันที่เริ่มต้นของรายงาน": "Report start date",
    "วันที่สิ้นสุดของรายงาน": "Report end date",
    "ประเภท": "Type",
    "รวม": "Total",
    "ภาพรวมรอบบิล": "Billing cycle overview",
    "ค่ามิเตอร์รายเครื่อง": "Printer meters",
    "ยอดใช้งานและค่าใช้จ่าย": "Usage & cost",
    "รายผู้ใช้": "Users",
    "แนวโน้ม": "Trends",
    "ช่วงรายงาน:": "Report period:",
    "แสดงรายละเอียดค่าใช้จ่าย": "Show cost details",
    "รีเฟรช": "Refresh",
    "ยอดใช้งานรวม": "Total usage",
    "ค่าใช้จ่ายรวม": "Total cost",
    "พิมพ์สี": "Color print",
    "พิมพ์ขาวดำ": "B&W print",
    "สำเนาสี": "Color copy",
    "สำเนาขาวดำ": "B&W copy",
    "แนวโน้มการใช้งาน": "Usage trend",
    "ไม่มี Counter แยกประเภท": "No separate counter",
    "ยังไม่มีข้อมูลสำหรับแสดงใน Overview": "No data to display in Overview",
    "ค่าใช้จ่ายสุทธิ": "Net cost",
    "เครื่องพิมพ์": "Printers",
    "เครื่อง": "Printer",
    "สถานะ": "Status",
    "หน้า": "pages",
    "บาท": "THB",
    "สี": "Color",
    "ขาวดำ": "B&W",
    "ระหว่างวัน": "Provisional",
    "ยืนยันแล้ว": "Confirmed",
    "รายละเอียด": "Details",
    "ทั้งหมด": "All",
    "ปัจจุบัน": "Current",
    "วันนี้": "Today",
    "รายวัน": "Daily",
    "รายสัปดาห์": "Weekly",
    "รายเดือน": "Monthly",
    "รายปี": "Yearly",
    "ค้นหา": "Search",
    "บันทึก": "Save",
    "ยกเลิก": "Cancel",
    "ย้อนกลับ": "Back",
    "← ย้อนกลับ": "← Back",
    "ถัดไป →": "Next →",
    "ตรวจสอบ": "Review",
    "สำเร็จ": "Success",
    "ข้อผิดพลาด": "Error",
    "ไม่มีข้อมูล": "No data",
    "ยังไม่มีข้อมูล": "No data yet",
    "ชื่อเครื่อง": "Printer name",
    "ชื่อรุ่น": "Model",
    "สถานะเครื่องพิมพ์": "Printer status",
    "ปริมาณการใช้งาน": "Usage",
    "ค่า": "Value",
    "ดูอย่างเดียว": "read-only",
    "ไม่พบ User Authentication / Account Track ที่เปิดใช้งาน": "No enabled User Authentication / Account Track data",
    "ยังไม่มีข้อมูล User / Account ในช่วงนี้": "No User / Account data for this period",
    "ยังไม่มีข้อมูลเครื่องพิมพ์ในช่วงนี้": "No printer data for this period",
    "ยังไม่มีข้อมูลการใช้งานรายวัน": "No daily usage data",
    "ยังไม่มีข้อมูลการใช้งานรายเดือน": "No monthly usage data",
    "ยังไม่มีข้อมูลการใช้งานรายปี": "No yearly usage data",
    "หักส่วนลดกระดาษเสียจากค่าใช้จ่าย": "Deduct waste-paper discount from cost",
    "ยังไม่มีประวัติ V4.6 · นำเข้าได้จาก Setup Wizard": "No V4.6 history yet · Import it from Setup Wizard",
    "อ่านข้อมูลทันที": "Read now",
    "อ่านข้อมูลล่าสุด": "Read latest data",
    "อ่านข้อมูลล่าสุดจากเครื่องพิมพ์ทุกเครื่อง": "Read latest data from every printer",
    "ดูสถานะการอ่าน": "View reading status",
    "ดูสถานะและประวัติการอ่านข้อมูล": "View reading status and history",
    "เชื่อมต่อและอ่านข้อมูลได้": "Connected and reading successfully",
    "เชื่อมต่อแล้ว": "Connected",
    "หมึก": "Toner",
    "อ่านค่าทุกเครื่องทันที": "Read all printers now",
    "กำลัง Sync": "Syncing",
    "Sync ล่าสุด": "Last sync",
    "ข้อมูลล่าสุด": "Latest data",
    "ยังไม่เคย Sync สำเร็จ": "No successful reading yet",
    "ข้อมูลล่าช้า": "Data delayed",
    "พร้อมใช้งาน": "Ready",
    "ตั้งค่า KOMI Report V5": "Set up KOMI Report V5",
    "ข้อมูลองค์กร": "Organization",
    "องค์กร": "Organization",
    "ข้อมูลสำหรับเริ่มใช้งาน": "Information to get started",
    "มี KOMI Report เครื่องหลักอยู่แล้ว?": "Already have a KOMI Report Primary?",
    "มีเครื่องหลักอยู่แล้ว": "Already have a Primary",
    "เชื่อมต่อ KOMI Report เครื่องหลัก": "Connect to a KOMI Report Primary",
    "ระบุ Primary IP หรือค้นหาเครื่องหลักในเครือข่าย LAN": "Enter the Primary IP or search for it on the LAN.",
    "ค้นหาอัตโนมัติ": "Search automatically",
    "พบ KOMI Report เครื่องหลักในระบบ": "KOMI Report Primary found",
    "ดึงการตั้งค่า": "Import settings",
    "กำลังตรวจสอบการเชื่อมต่อ…": "Checking connectivity…",
    "ตรวจสอบการเชื่อมต่อไม่ผ่าน": "Connectivity check failed",
    "ยังเชื่อมต่อบริการที่จำเป็นได้ไม่ครบ": "Some required services could not be reached",
    "คัดลอกรายละเอียด": "Copy details",
    "คัดลอกแล้ว": "Copied",
    "ทดสอบอีกครั้ง": "Test again",
    "ค้นหาใน LAN แล้วดึงเฉพาะบริษัท เครื่องพิมพ์ ราคา และรอบบิล · ไม่คัดลอกรหัสผ่านหรือประวัติ": "Search the LAN and copy only company, printer, price and billing settings · passwords and history are never copied",
    "ค้นหาเครื่องหลัก": "Find Primary",
    "นำเครื่องพิมพ์เข้าระบบ": "Add printers securely",
    "ตั้งค่าราคา": "Configure pricing",
    "ราคา": "Pricing",
    "ค้นหาและเชื่อมต่อ": "Discover & connect",
    "ตั้งค่า Pricelist": "Configure price list",
    "ตรวจสอบและเริ่มใช้งาน": "Review & get started",
    "ทดสอบการเชื่อมต่อ": "Test connection",
    "ค้นหาเครื่องพิมพ์อัตโนมัติ": "Find printers automatically",
    "ค้นหาอีกครั้ง": "Search again",
    "ยกเลิกการค้นหา": "Cancel search",
    "ค้นหาไม่พบ? ใช้วิธีอื่น": "Can't find it? Try another method",
    "ซ่อนวิธีอื่น": "Hide other methods",
    "กำหนดช่วง IP": "Specify an IP range",
    "เพิ่ม IP ด้วยตนเอง": "Add IP addresses manually",
    "ตรวจสอบเครื่องที่เลือก": "Check selected printers",
    "กำลังทดสอบพร้อมกัน…": "Testing connections…",
    "เลือกแล้ว 0/3": "Selected 0/3",
    "พร้อมสแกนเครือข่าย": "Ready to scan the network",
    "มีประวัติการใช้งานจาก KOMI Report V4.6?": "Have usage history from KOMI Report V4.6?",
    "นำเข้า Meter/Usage History ตาม Slot · เปลี่ยนเครื่องได้โดยประวัติไม่ขาด และไม่แตะ Billing Ledger": "Import meter/usage history by Slot · printer replacement keeps history continuous and Billing Ledger is unchanged",
    "นำเข้าประวัติ V4.6…": "Import V4.6 history…",
    "กำหนด Slot และจุดติดตั้ง": "Assign Slots and installation points",
    "ชื่อจุดติดตั้ง / แผนก": "Installation point / department",
    "คลิกเพื่อเลือก": "Click to select",
    "เลือก": "Select",
    "สิทธิ์เข้าถึง": "Access",
    "ออนไลน์": "Online",
    "ออฟไลน์": "Offline",
    "พร้อม": "Ready",
    "ยังไม่ทดสอบ": "Not tested",
    "ข้อมูลไม่ครบ": "Incomplete information",
    "กรุณากรอกชื่อบริษัท": "Enter the company name to continue",
    "ตกลง": "OK",
    "ยังทดสอบไม่ผ่าน": "Connection test incomplete",
    "ตรวจสอบการตั้งค่า →": "Review settings →",
    "บันทึกและเริ่มใช้งาน": "Save & get started",
    "ตรวจสอบก่อนเริ่มใช้งาน": "Review before getting started",
    "เครื่องที่เลือก": "Selected printers",
    "วิธีใช้ราคา": "Pricing method",
    "ใช้ราคาเดียวกันทุกเครื่อง": "Same for all printers",
    "ตั้งราคาแยกรายเครื่อง": "Prices by printer",
    "ตั้งค่าราคาภายหลัง": "Set prices later",
    "วันที่เริ่มใช้ราคาชุดนี้": "Price list effective date",
    "เริ่มนับ Usage วันนี้": "Start tracking usage today",
    "พร้อมเริ่มใช้งาน": "Ready to get started",
    "ตรวจสอบทีละส่วนก่อนบันทึก": "Review each section before saving",
    "แก้ไข": "Edit",
    "ข้อมูลและการทำงานเบื้องหลัง": "Data & background operation",
    "ข้อมูลลงทะเบียน": "Registration data",
    "ยังไม่ส่ง": "Not sent",
    "ระบุชื่อบริษัทสำหรับแสดงในรายงานและการลงทะเบียนโปรแกรม ส่วนวันที่เริ่มใช้และ Version ระบบกำหนดให้เพื่อป้องกันข้อมูลผิด": "Enter the company name shown in reports and used for registration. The start date and version are set automatically to prevent errors.",
    "ชื่อบริษัท *": "Company name *",
    "ชื่อบริษัท:": "Company:",
    "วันที่เริ่มใช้งาน": "Start date",
    "Version ที่ใช้": "Version",
    "เลือกตำแหน่ง…": "Choose location…",
    "นำเข้าฐานข้อมูลเดิม…": "Import existing database…",
    "สร้าง Database ใหม่ที่ Path นี้ · การนำเข้า V4.6 จะนำเข้าเฉพาะ Meter/Usage History": "Create the new database at this path · V4.6 import includes Meter/Usage History only",
    "เช่น บริษัท ตัวอย่าง จำกัด": "e.g. Example Company Limited",
    "<b>ขอบเขตข้อมูลที่ปลอดภัย:</b> Registration ส่ง Serial Number, Model และสถานะเลือกใช้ตาม ประกาศข้อมูลการลงทะเบียน · ไม่ส่ง IP, MAC, hostname, Credential, Meter, ผู้ใช้, เอกสาร หรือ Log": "<b>Safe data boundary:</b> Registration sends serial number, model, and selected state under the Registration Data Notice · it never sends IP, MAC, hostname, credentials, meters, users, documents, or logs.",
    "ประกาศข้อมูลการลงทะเบียน": "Registration Data Notice",
    "ดูข้อมูลที่ส่ง": "View data sent",
    "เปิดดูประกาศข้อมูลการลงทะเบียน": "Open the Registration Data Notice",
    "ฉันได้อ่านและรับทราบข้อมูลการลงทะเบียนฉบับนี้": "I have read and acknowledge this Registration Data Notice",
    "รับทราบประกาศข้อมูลการลงทะเบียน": "Acknowledge the Registration Data Notice",
    "<b>SETUP LAB</b> · หน้านี้ใช้ Wizard ตัวจริง แต่ใช้ฐานข้อมูลชั่วคราวและ Virtual Printer บน LAN ข้อมูลจะไม่ปนกับโปรแกรมที่ใช้งานอยู่": "<b>SETUP LAB</b> · This is the real Wizard using a temporary database and a Virtual Printer on the LAN. Its data is isolated from the installed application.",
    "สแกน Konica Minolta ในเครือข่าย LAN ที่เชื่อมต่ออยู่": "Scan the connected LAN for Konica Minolta printers",
    "ใช้เมื่อเครื่องพิมพ์อยู่นอกช่วงเครือข่ายที่ค้นหาอัตโนมัติ": "Use this when a printer is outside the automatically detected network range",
    "พร้อมค้นหา · ระบบยังไม่ได้สแกนเครือข่าย": "Ready to search · the network has not been scanned yet",
    "เลือกเครื่อง → ตรวจสอบ → สถานะพร้อมใช้งาน จึงกดถัดไปได้": "Select printers → verify connections → continue when every selected printer is ready",
    "ตรวจสอบ SNMP และ Web ของเครื่องพิมพ์ที่เลือก": "Verify SNMP and Web Connection for the selected printers",
    "<b>พร้อมนำเครื่องพิมพ์เข้าระบบ</b><br>เมื่อกดบันทึก ระบบจะเก็บการตั้งค่าในเครื่องและเริ่มตรวจมิเตอร์ตามรอบที่กำหนด": "<b>Ready to add printers</b><br>Saving stores the configuration on this computer and starts scheduled meter checks.",
    "กำหนดราคาต่อหน้าสำหรับ A4/A3 สีและขาวดำ · ราคา 0.00 หมายถึงไม่คิดค่าใช้จ่าย": "Set per-page prices for A4/A3 Color and B&W · 0.00 means no charge",
    "รายการตั้งแต่วันนี้จะใช้ราคาชุดนี้": "Usage from this date will use this price list",
    "<b>ยังไม่คิดค่าใช้จ่ายในขณะนี้</b><br>ระบบจะบันทึกราคา 0.00 ทุกประเภท และสามารถตั้งราคาจริงภายหลังได้จาก Settings": "<b>No charges for now</b><br>All prices will be saved as 0.00. You can configure actual prices later in Settings.",
    "ราคาสำหรับทุกเครื่อง": "Price list for all printers",
    "หน่วย: บาทต่อหน้าที่พิมพ์ · ใส่ 0.00 สำหรับรายการที่ไม่คิดเงิน": "Unit: THB per printed page · enter 0.00 for items that are not charged",
    "ราคาแยกรายเครื่อง": "Price list by printer",
    "กำหนด 4 ราคาของแต่ละเครื่องแยกกัน · แสดงเฉพาะเครื่องที่เลือกในขั้นแรก": "Configure four prices for each printer · only selected printers are shown",
    "ขนาดกระดาษ": "Paper size",
    "สี (Color)": "Color",
    "ขาวดำ (B&W)": "B&W",
    "บาท/หน้า": "THB/page",
    "รอบบิลและส่วนลด": "Billing cycle and discount",
    "หักเปอร์เซ็นต์นี้ออกจากยอดค่าใช้จ่ายรวม": "Deduct this percentage from the total cost",
    "เดือนที่ไม่มีวันที่เลือก จะใช้วันสุดท้ายของเดือน": "Shorter months use their final day",
    "ค่าเริ่มต้นที่แนะนำ  ·  ส่วนลดกระดาษเสีย 2%  ·  สิ้นสุดรอบบิลวันที่ 31": "Recommended defaults · 2% waste-paper discount · billing cycle ends on day 31",
    "ค่าแนะนำ: กระดาษเสีย 2% · ตัดรอบวันที่ 31": "Recommended: 2% waste paper · billing ends on day 31",
    "ค้นหาเครื่องพิมพ์ →": "Find printers →",
    "ขั้นที่ 1: กรอกชื่อบริษัท แล้วไปเลือกเครื่องพิมพ์": "Step 1: Enter the company name, then choose printers",
    "ขั้นที่ 1: กรอกชื่อบริษัท · วันที่เริ่มใช้และ Version มาจากระบบอัตโนมัติ": "Step 1: Enter the company name · the start date and version are set automatically",
    "ขั้นที่ 2: ค้นหา เลือก และตรวจสอบเครื่องพิมพ์ก่อนนำเข้าระบบ": "Step 2: Find, select, and verify printers before adding them",
    "ขั้นที่ 3: ตั้งราคาตอนนี้ หรือเลือกตั้งค่าภายหลังอย่างชัดเจน": "Step 3: Configure pricing now or explicitly choose to configure it later",
    "ขั้นที่ 4: ตรวจสอบแต่ละส่วนก่อนนำเครื่องพิมพ์เข้าระบบ": "Step 4: Review every section before adding the printers",
    "✓  องค์กร": "✓  Organization",
    "✓  เครื่องพิมพ์": "✓  Printers",
    "✓  ราคา": "✓  Pricing",
    "✓  รอบบิล": "✓  Billing cycle",
    "✓  ข้อมูลและการทำงานเบื้องหลัง": "✓  Data and background operation",
    "✓  ข้อมูลลงทะเบียน": "✓  Registration data",
    "IP เริ่มต้น": "Start IP",
    "IP สิ้นสุด": "End IP",
    "สแกนได้สูงสุด 1,024 IP ต่อครั้ง": "Scan up to 1,024 IP addresses at a time",
    "เริ่ม Advanced scan": "Start advanced scan",
    "กรอก IP ของเครื่องที่ต้องการตั้งค่าได้สูงสุด 3 เครื่อง · Username ใช้ administrator": "Enter up to three printer IP addresses · the username is administrator",
    "เพิ่มเครื่องที่กรอก": "Add entered printers",
    "Slot คือจุดติดตั้งหรือแผนก · เปลี่ยนเครื่องในอนาคตให้ใช้ Slot เดิมเพื่อให้ประวัติต่อเนื่อง": "A Slot represents an installation point or department · keep the same Slot when replacing a printer so its history remains continuous",
    "เช่น แผนกบัญชี": "e.g. Accounting department",
    "บันทึกและเปิดโปรแกรม": "Save & open the application",
    "องค์กร  ·  1 / 4": "Organization  ·  1 / 4",
    "เครื่องพิมพ์  ·  2 / 4": "Printers  ·  2 / 4",
    "ราคา  ·  3 / 4": "Pricing  ·  3 / 4",
    "ตรวจสอบ  ·  4 / 4": "Review  ·  4 / 4",
    "ข้อมูลวันนี้": "Today's data",
    "วันที่": "Date",
    "วัน": "days",
    "เดือน": "month",
    "รอบบิล": "Billing cycle",
    "ผู้ใช้งาน": "Users",
    "บัญชี": "Account",
    "จำนวนหน้า": "Page count",
    "ค่าใช้จ่าย": "Cost",
    "กำลังโหลดข้อมูล...": "Loading data...",
    "กำลังสร้างหน้าจอ...": "Building workspace...",
    "กำลังเตรียมฐานข้อมูล...": "Preparing database...",
    "กำลังเริ่มต้นโปรแกรม...": "Starting application...",
    "เกิดข้อผิดพลาด": "An error occurred",
    "บันทึกไม่สำเร็จ": "Could not save",
    "เปิด KOMI Report": "Open KOMI Report",
    "  ▸   ภาพรวม": "  ▸   Overview",
    "  ▸   อุปกรณ์": "  ▸   Devices",
    "  ▸   นำเข้า": "  ▸   Import",
    "  ▸   รายงาน": "  ▸   Reports",
    "  ▸   บันทึกการซิงก์": "  ▸   Sync Log",
    "  ▸   ตั้งค่า": "  ▸   Settings",
    "  ▸   คู่มือ": "  ▸   Manual",
    "ปกติ": "Normal",
    "งานสี": "Color jobs",
    "ยอดใช้งาน": "Usage",
    "ภาพรวมวันนี้": "Today's overview",
    "ดูรายงานฉบับเต็ม": "View full report",
    "ปริมาณหมึก": "Toner levels",
    "✏️  แก้ไข": "✏️  Edit",
    "🗑  ลบที่เลือก": "🗑  Delete selected",
    "📥  นำเข้าไฟล์": "📥  Import file",
    "📥  นำเข้ารีพอร์ต": "📥  Import report",
    "📋  ประวัติการอัพโหลดไฟล์": "📋  Import history",
    "ประเภทงาน": "Job type",
    "ส่งออก PNG": "Export PNG",
    "จัดกราฟพอดี": "Fit chart",
    "ทุกช่วง": "All periods",
    "รอบบิลปีนี้": "This year's billing cycles",
    "มุมมอง:": "View:",
    "ช่วงรอบบิล:": "Billing period:",
    "อุปกรณ์ที่แสดง:": "Displayed printers:",
    "ล้าง Live Log": "Clear live log",
    "อ่านสถานะ Cache / DB": "Read Cache / DB status",
    "เวลาเริ่มงาน": "Workday starts",
    "เวลาเลิกงาน": "Workday ends",
    "รอบ SNMP": "SNMP interval",
    "Web ช่วงปกติ": "Normal Web interval",
    "โหลดเพิ่ม": "Load more",
    "ดูรายละเอียด": "View details",
    "เปลี่ยน path": "Change path",
    "📂  เปิดโฟลเดอร์": "📂  Open folder",
    "การตั้งค่าหลัก": "General settings",
    "📖  คู่มือการใช้งาน": "📖  User manual",
    "หมายเหตุสำคัญ": "Important notes",
    "ขั้นตอนภาพรวม": "Workflow overview",
    "อ่านข้อมูลตอนนี้": "Read data now",
    "รายการที่ปรับได้:": "Configurable items:",
    "การคำนวณค่าใช้จ่าย": "Cost calculation",
    "เปิด Diagram แบบเต็ม": "Open full diagram",
    "แก้ไขภายหลัง": "Can be changed later",
    "1. กฎการ Sync": "1. Sync rules",
    "2. การเก็บข้อมูล": "2. Data storage",
    "A3 สี :": "A3 Color:",
    "A4 สี :": "A4 Color:",
    "A3 ขาวดำ :": "A3 B&W:",
    "A4 ขาวดำ :": "A4 B&W:",
    "เครื่อง 1 :": "Printer 1:",
    "เครื่อง 2 :": "Printer 2:",
    "เครื่อง 3 :": "Printer 3:",
    "⚙️  ตั้งค่า": "⚙️  Settings",
    "% กระดาษเสีย :": "Waste paper %:",
    "วันตัดรอบบิล :": "Billing-cycle end day:",
    "📅  วันตัดรอบบิล": "📅  Billing-cycle end day",
    "บันทึกการตั้งค่า": "Save settings",
    "📥  นำเข้า Parser": "📥  Import parser",
    "2  รอบบิลและรายงาน": "2  Billing & reports",
    "💾  บันทึกวันตัดรอบ": "💾  Save billing day",
    "↺  เริ่มตั้งค่าใหม่": "↺  Start setup again",
    "🔄  รีเซท การตั้งค่า": "🔄  Reset settings",
    "🖨  ชื่อเครื่องพิมพ์": "🖨  Printer names",
    "เปลี่ยนโฟลเดอร์สำรอง": "Change archive folder",
    "⚠️  รีเซท การตั้งค่า": "⚠️  Reset settings",
    "💾  บันทึก Price List": "💾  Save price list",
    "💾  บันทึกชื่อเครื่อง": "💾  Save printer names",
    "Web ช่วงเริ่ม/เลิกงาน": "Web at workday boundaries",
    "เรียกเมื่อ Meter เพิ่ม": "Trigger when Meter increases",
    "💾  บันทึก % กระดาษเสีย": "💾  Save waste-paper %",
    "🗑  ล้างข้อมูลการใช้งาน": "🗑  Clear usage history",
    "🗑  รีเซท Parser ทั้งหมด": "🗑  Reset all parsers",
    "ค่าปัจจุบันถูกบันทึกแล้ว": "Current settings saved",
    "ตรวจสถานะและ Total Meter": "Check status and Total Meter",
    "🔧  เปิดการตั้งค่า Parser": "🔧  Open parser settings",
    "แก้ไขเครื่องและ Pricelist": "Edit printers and price lists",
    "1  เครื่องพิมพ์และ Pricelist": "1  Printers & price lists",
    "เลือก Counter ที่แสดงในรายงาน": "Choose counters shown in reports",
    "📄  % กระดาษเสีย (Waste Paper)": "📄  Waste-paper discount (%)",
    "โฟลเดอร์เก็บไฟล์สำรอง (Imported):": "Imported-file archive folder:",
    "📋  ประวัติการเปลี่ยนแปลงการตั้งค่า": "📋  Configuration change history",
    "⚠️  ล้างข้อมูล หรือเริ่มตั้งค่าใหม่": "⚠️  Clear data or start setup again",
    "💰  ราคาต่อแผ่น (บาท) — แยกแต่ละเครื่อง": "💰  Per-page prices (THB) — by printer",
}


# Ordered longest-first at runtime. These fragments cover formatted/dynamic
# status messages while preserving numbers, printer names and technical terms.
_PHRASES: dict[str, str] = {
    "หลังเปิดโปรแกรมครั้งถัดไป:": "After the next app start:",
    "กำลังใช้งาน:": "In use:",
    " น.": "",
    "เช่น ": "e.g. ",
    "ค่าเริ่มต้น:": "Default:",
    "ระบบจะค้นหาเฉพาะเครือข่าย LAN ที่เครื่องนี้เชื่อมต่อ": "The system searches only the LAN connected to this computer",
    "เลือกเครื่องพิมพ์ได้สูงสุด": "Select up to",
    "พร้อมนำเข้าระบบ": "Ready to add",
    "ผ่าน SNMP และ Web ครบแล้ว": "all SNMP and Web Connection checks passed",
    "พร้อมใช้งาน · SNMP + Web ผ่าน": "Ready · SNMP + Web passed",
    "บันทึกไว้ · รอตรวจสอบรอบนี้": "Saved · waiting for verification in this session",
    "วันที่ ": "Day ",
    " ของเดือน": " of the month",
    "เริ่มใช้งาน": "Started",
    "พร้อมใช้งาน · Meter": "Ready · Meter",
    "ตั้งค่าภายหลัง": "Configure later",
    "ขณะนี้ราคา 0.00 ทุกประเภทและยังไม่คิดค่าใช้จ่าย": "all prices are currently 0.00 and no charges are calculated",
    "ยังไม่เริ่มคิดค่าใช้จ่าย": "Charges are not being calculated yet",
    "ตั้งราคาและรอบบิลภายหลังได้จาก Settings": "Pricing and billing cycle can be configured later in Settings",
    "เก็บในเครื่อง:": "Stored on this computer:",
    "บริษัท, IP, Serial, Credential, Meter และราคา": "company, IP address, serial number, credential, meter, and pricing",
    "ส่งออกภายนอกตอนนี้:": "Sent externally now:",
    "ไม่มี · ตรวจ Meter ผ่าน SNMP ทุก 5 นาที และอ่านหน้าเครื่องเมื่อ Total Meter เพิ่ม": "none · meters are checked via SNMP every 5 minutes and printer pages are read when Total Meter increases",
    "ซองข้อมูลที่จะส่งเมื่อระบบพร้อม:": "Registration envelope when the service is ready:",
    "รุ่นเครื่อง ": "printer models ",
    "ไม่ส่ง:": "Never sent:",
    "ผู้ใช้ หรือเอกสาร": "users or documents",
    "สถานะ:": "Status:",
    "ยังไม่ส่ง · รอ Registration API และประกาศข้อมูล": "not sent · waiting for the Registration API and Data Notice",
    "จบการทดสอบ": "Finish test",
    "ซ่อน Counter ที่มีค่าเป็น 0": "Hide zero-value counters",
    "ซ่อน Counter ที่เป็น 0": "Hide zero-value counters",
    "User Authentication / Account Track ที่เปิดใช้งาน": "enabled User Authentication / Account Track data",
    "RAM · ดูอย่างเดียว": "RAM · read-only",
    "สถานะระบบและเวลาซิงก์ล่าสุด": "System status and latest sync",
    "สถานะยอดยืนยันและยอดระหว่างวัน": "Confirmed and provisional status",
    "แนวโน้มย้อนหลัง 12 เดือน": "12-month trend",
    "ภาพรวมสถานะและยอดใช้งานวันนี้": "Today's status and usage overview",
    "ภาพรวมการใช้งานและสถานะเครื่องพิมพ์": "Usage and printer status overview",
    "ตัวกรองช่วงเวลา": "Period filter",
    "กราฟแนวโน้มการใช้งานแยกตามเครื่อง": "Usage trend by printer",
    "แยกประเภทงานรายเครื่องตาม Counter ที่เครื่องส่ง": "Operation mix by printer from reported counters",
    "Print ในช่วงนี้": "Print in this period",
    "Copy ในช่วงนี้": "Copy in this period",
    "ไม่พบข้อมูลแยกประเภท": "Operation breakdown unavailable",
    "คิดรวม % กระดาษเสีย": "Include waste-paper %",
    "คิดค่าใช้จ่ายหลังรวมเปอร์เซ็นต์กระดาษเสีย": "Calculate cost after applying the waste-paper percentage",
    "เปิด: ใช้ยอดสุทธิหลังคิด % กระดาษเสียจาก Billing Ledger\nปิด: ใช้ยอดก่อนคิด % กระดาษเสีย โดยจำนวนหน้าไม่เปลี่ยน": "On: use net cost after the Billing Ledger waste-paper percentage\nOff: use gross cost; page counts do not change",
    "แสดงชื่อ Counter และค่าตามที่เครื่องส่งมาโดยตรง · ไม่ Map กระดาษ ไม่เปลี่ยนชื่อ และไม่เดาค่าที่เครื่องไม่ได้ส่ง": "Shows the exact counter names and values reported by each printer; paper sizes are not mapped, labels are not renamed, and missing values are never inferred",
    "ผู้ใช้": "Users",
    "กลุ่มงาน": "Operation group",
    "ประเภท Counter (ชื่อจากเครื่อง)": "Counter type (printer label)",
    "ยังไม่มี Raw Counter ในช่วงวันที่เลือก": "No raw counters in the selected period",
    "ยังไม่มี Raw Counter แยกผู้ใช้ / Account ในช่วงวันที่เลือก": "No user or account raw counters in the selected period",
    "ยังไม่มี Raw Counter รายวันในช่วงวันที่เลือก": "No daily raw counters in the selected period",
    "การตั้งค่าขั้นสูง": "Advanced Settings",
    "เปิด": "Open",
    "ยังไม่บันทึกใน Billing Ledger": "not posted to the Billing Ledger",
    "ยอดระหว่างวัน": "Provisional usage",
    "Sync ล่าสุด": "Last sync",
    "หน้าจออัปเดต": "Screen updated",
    "ภาพรวมการใช้งาน ค่าใช้จ่าย และข้อมูลย้อนหลังตามรอบบิล": "Usage, cost and billing-cycle history",
    "ข้อมูลวันนี้เป็นค่าระหว่างวัน ยังไม่ถูกบันทึกลง Billing Ledger": "Today's values are provisional and have not been posted to the Billing Ledger",
    "ไม่พบ User Authentication / Account Track ในรอบบิลนี้": "No User Authentication / Account Track data in this billing cycle",
    "ทุกเครื่องที่เลือกต้องผ่านทั้ง SNMP และ Web Connection ก่อนดำเนินการ": "Every selected printer must pass both SNMP and Web Connection tests before continuing",
    "สแกน Konica Minolta ในเครือข่าย แล้วคลิกแถวเพื่อเลือกได้พร้อมกันสูงสุด 3 เครื่อง": "Scan the network for Konica Minolta printers, then select up to three rows",
    "คลิกแถวเพื่อเลือก/ยกเลิกเลือก": "Click a row to select or deselect",
    "เครื่องที่เลือกต้องผ่าน SNMP และ Web Connection ก่อนดำเนินการ": "Selected printers must pass SNMP and Web Connection tests before continuing",
    "กำหนดราคาต่อหน้าสำหรับ A4/A3 สีและขาวดำ": "Set per-page prices for A4/A3 Color and B&W",
    "ราคา 0.00 หมายถึงไม่คิดค่าใช้จ่าย": "A price of 0.00 means no charge",
    "ใช้ราคาชุดเดียวกันทุกเครื่อง หรือกำหนดราคาให้แต่ละเครื่องแยกกัน": "Use one price list for all printers or configure each printer separately",
    "กำหนดวันสิ้นสุดรอบบิลและส่วนลดกระดาษเสีย": "Set the billing-cycle end day and waste-paper discount",
    "เดือนที่ไม่มีวันที่ 31 ใช้วันสุดท้ายแทน": "Shorter months use their final day",
    "เมื่อกดบันทึก ระบบจะเก็บการตั้งค่า เปิด Background และไปหน้า Import": "Saving stores the configuration, starts background metering and opens Import",
    "ยืนยันแล้วจาก Billing Ledger": "Confirmed from Billing Ledger",
    "วันนี้จาก Daily Cache": "Today from Daily Cache",
    "รวมปัจจุบัน": "Current total",
    "ยอดยืนยันจาก Posted Ledger": "Confirmed usage from Posted Ledger",
    "ค่าใช้จ่ายประมาณการ": "Estimated cost",
    "ยังไม่มี Posted Ledger": "No Posted Ledger yet",
    "ยังไม่มีข้อมูลสำหรับช่วงรายงานนี้": "No data for this report period",
    "ยังไม่ได้ตั้งค่าเครื่องพิมพ์": "No printers configured",
    "ไปที่ Settings เพื่อเพิ่ม": "Go to Settings to add",
    "กำลังสแกน Konica Minolta ใน": "Scanning for Konica Minolta printers in",
    "สแกนเครือข่ายเสร็จแล้ว": "Network scan complete",
    "สแกนอัตโนมัติไม่ได้": "Automatic scan unavailable",
    "เลือกแล้ว": "Selected",
    "ทดสอบการเชื่อมต่อผ่านแล้ว": "Connection test passed",
    "ตั้งชื่อเรียกเครื่องก่อนทำขั้นตอนถัดไป": "Name each printer before continuing",
    "กำลังทดสอบ": "Testing",
    "ไม่สามารถเชื่อมต่อได้": "Could not connect",
    "ยืนยันแล้ว": "Posted",
    "วันนี้ +": "Now +",
    "ประมาณการ": "Estimated",
    "ข้อมูลล่าสุด": "Latest data",
    "ตรวจสอบ Sync Log": "Review Sync Log",
    "ยอดรวม Meter": "Total Meter",
    "รับข้อมูลรายเครื่อง": "Read each printer",
    "ตรวจผลรวม": "Validate totals",
    "ตรงกันทั้งหมด": "all matched",
    "อ่านได้": "Read",
    "ล่าสุด": "latest",
    "รายเครื่อง": "By printer",
    "รายละเอียดวันนี้": "Today's details",
    "รวม Public User": "Include Public User",
    "รอ Scheduler เริ่มรอบแรก": "Waiting for the first scheduler cycle",
    "กำลังเริ่มต้นการอ่าน": "Starting readings for",
    " เครื่องรอ Scheduler หรือกำลังอ่าน Meter": " printers waiting for the scheduler or reading meters",
    "ทุกเครื่องปกติ": "All printers are ready",
    "ต้องตรวจสอบ": "Needs attention:",
    "Web Meter ล่าสุดตามรายการด้านล่าง": "latest Web Meter readings are listed below",
    "Web Meter ล่าสุด": "Latest Web Meter",
    "ดูคำแนะนำในแต่ละรายการด้านล่าง": "review the guidance for each item below",
    "ยังไม่มีการอ่าน Web Meter ที่สำเร็จในรอบนี้": "No successful Web Meter reading in this session",
    "รอรอบแรก": "Waiting for first reading",
    "เชื่อมต่อและอ่านข้อมูลได้": "Connected and reading successfully",
    "เชื่อมต่อแล้ว": "Connected",
    "เปิดหน้าตั้งค่าเครื่อง:": "Open printer settings:",
    "สถานะ ": "Status: ",
    "เลือก ": "Select ",
    "ดูเหตุการณ์ที่อ่านจริงจาก": "View actual read events from",
    "ตลอด 1 วัน": "across the day",
    "วันนี้จะอยู่ใน Cache และแพ็กเป็น Daily Record เมื่อโปรแกรมพบว่าเปลี่ยนวัน": "today remains in Cache and is packed into a Daily Record after the date changes",
    "หักออกจากยอดรวมก่อนเก็บเป็น Ledger": "Deducted from the total before posting to the Ledger",
    "พบ OS registration สำหรับเปิดอัตโนมัติแล้ว": "Auto-start OS registration found",
    "เปิดอัตโนมัติเมื่อ Login และย่อใน System Tray": "Start at login and minimize to the System Tray",
    "ใช้สำหรับหักค่าใช้จ่ายกระดาษเสียในรายงานรายเดือน": "Used to discount waste-paper cost in monthly reports",
    "ตรวจรายชื่อ 1–3 เครื่อง, IP, Serial, Credential และราคาต่อหน้า": "Review 1–3 printers, IPs, serial numbers, credentials and per-page prices",
    "รีเซทค่าตั้งค่า": "Reset configuration",
    "กำลังใช้งาน (อ่านอย่างเดียว)": "Current database (read-only)",
    "เปิดหน้าปรับจูน Parser": "Open parser tuning",
    "เลือกให้ตรงกับสิ่งที่ต้องการ": "Choose the operation carefully",
    "แบ่งตามงานที่มีผลต่อรอบบิลและ Background": "Grouped by billing and background impact",
    "รายการที่บันทึกแล้วมีผลกับ Ledger ใหม่เท่านั้น": "Saved changes affect new Ledger entries only",
    "การย้าย Database path ยังไม่รองรับ": "Moving the Database path is not supported",
    "การย้าย Database path ยังไม่รองรับใน V5 local release": "Moving the database is not supported in the V5 local release",
    "ฐานข้อมูลที่กำลังใช้งาน (อ่านอย่างเดียว):": "Current database (read-only):",
    "ค่าเริ่มต้นยังรอการบันทึก": "Default schedule is ready to save",
    "ตั้งเวลาอ่านข้อมูลไว้": "Reading schedule has",
    "หากไม่แน่ใจ ไม่จำเป็นต้องเปลี่ยนค่ารายละเอียด": "If unsure, keep the recommended schedule.",
    "เครื่องนี้:": "This computer:",
    "เครื่องอื่นใน LAN:": "Other computers on the LAN:",
    "ตั้งรหัสแล้ว · Username:": "Access code set · Username:",
    "ระบบไม่แสดงรหัสปัจจุบัน": "The current code is never displayed",
    "รหัส Web ต้องยาวอย่างน้อย": "The Web access code must contain at least",
    "รหัส Web ต้องไม่เกิน": "The Web access code must not exceed",
    "รหัส Web ต้องอยู่ในบรรทัดเดียว": "The Web access code must be on one line",
    "รหัส Web ต้องไม่มีช่องว่างที่ต้นหรือท้าย": "The Web access code must not start or end with spaces",
    "ยังไม่เคย Sync สำเร็จ": "No successful reading yet",
    "ครอบคลุม": "covering",
    "ตอนนี้อยู่ในช่วง": "Current schedule window:",
    "รายละเอียดแผนงานอยู่ที่แท็บ การทำงานอัตโนมัติ": "See the Automation tab for the schedule.",
    "มีประวัติการแก้ไข": "corrected history:",
    "ข้อมูลเก่าก่อนใช้ Ledger": "legacy records before the Ledger:",
    "ข้อมูลใหม่ที่ควรมี Ledger แต่หาย": "new records missing Ledger evidence:",
    "แสดง": "Showing",
    " จาก ": " of ",
    "V5 แสดง path ที่กำลังใช้งานแบบอ่านอย่างเดียว": "V5 shows the active path as read-only",
    "ในรุ่นนี้": "in this release",
    "เพื่อแก้ Mapping ของไฟล์ .txt": "to edit .txt file mappings",
    "ล้างเฉพาะประวัติ หรือกลับสู่หน้าตั้งค่าเครื่องพิมพ์ครั้งแรก": "clear usage history only, or return to first-time printer setup",
    "ชื่อเครื่อง, ราคา, วันตัดรอบ": "printer names, pricing, and billing cycle",
    "SNMP ทุก": "SNMP every",
    "● พร้อมทำงาน": "● Ready",
    "มีผลต่อยอด": "Effective:",
    "Reversal จับคู่แล้ว": "Paired reversal",
    "Reversal ยังไม่ครบคู่": "unpaired reversals:",
    "Hold แก้แล้ว": "Resolved hold",
    "Hold รอตรวจ": "holds for review:",
    "ถูกแทนที่": "Superseded",
    "มีผล": "Effective",
    "เป็นค่าเริ่มต้น": "to defaults",
    "เหตุการณ์ล่าสุด": "recent events",
    "แถวใหม่อยู่ด้านบน": "newest rows appear first",
    "คลิกแถวเพื่อดูรายละเอียดเทคนิค": "activate a row to view technical details",
    "ตอนนี้": "current time",
    "โหมด": "mode",
    "Web ช่วงปกติทุก": "normal Web interval every",
    "เป็นแผนที่ตั้งไว้": "This is the configured schedule",
    "ผลการอ่านจริงดูได้จากแท็บ ประวัติการอ่าน": "Actual results are available in the Reading history tab",
    "ค่าที่ปิด Ledger แล้วจะไม่ถูกคำนวณย้อนหลัง": "Closed Ledger entries are never recalculated",
}




_EN.update({
    "ช่วงที่แสดงอยู่": "Displayed period",
    "ช่วงที่เลือก": "Selected period",
    "เปอร์เซ็นต์แสดงความคืบหน้าตามขั้นตอน": "Percentage indicates progress through the export stages",
    "เปอร์เซ็นต์แสดงความคืบหน้าตามขั้นตอน\nสามารถใช้งานหน้ารายงานต่อได้ระหว่างรอ": "Percentage indicates progress through the export stages.\nYou can continue using the report while waiting.",
    "ไม่พบ User Authentication / Account Track ที่เปิดใช้งาน": "No enabled User Authentication / Account Track data",
    "User Authentication / Account Track (RAM · ดูอย่างเดียว)": "User Authentication / Account Track (RAM · read-only)",
    "กำลังยกเลิกการส่งออก…": "Cancelling export…",
    "โปรดรอจนยกเลิกเสร็จ ไฟล์เดิมจะยังคงอยู่": "Please wait for cancellation to finish. Your original file is preserved.",
    "กำลังยกเลิก…": "Cancelling…",
    "กำลังเตรียมส่งออก…": "Preparing export…",
    "ส่งออก Excel": "Export Excel",
    "กำลังส่งออก Excel": "Exporting Excel",
    "มีผลต่อยอด": "Included in billing",
    "Hold รอตรวจ": "Held for review",
    "Reversal ยังไม่ครบคู่": "Reversal awaiting replacement",
    "รายการแก้ไขทั้งหมด": "All corrections",
    "ประวัติการตั้งค่าร่วม": "Settings history",
    "สถานะการทำงานร่วมกัน": "Collaboration status",
    "ปิด": "Off",
    "เปิด 5 นาที": "Open for 5 minutes",
    "เปิดตลอด": "Always open",
    "กำลังเตรียมรายงาน…": "Preparing report…",
    "กำลังบันทึกไฟล์…": "Saving file…",
    "กำลังสร้างรายงานรายเครื่อง…": "Creating printer report…",
    "กำลังสร้างรายงานผู้ใช้…": "Creating user report…",
    "กำลังสร้างรายงานรายวัน…": "Creating daily report…",
    "กำลังสร้างรายละเอียดรายเครื่อง…": "Creating printer details…",
    "กำลังสร้างรายละเอียดผู้ใช้…": "Creating user details…",
    "กำลังสร้างรายละเอียดรายวัน…": "Creating daily details…",
    "กำลังเขียนไฟล์ Excel…": "Writing Excel file…",
    "ตรวจสอบมิเตอร์": "Meter review",
    "สถานะการอ่าน": "Reading status",
    "ใช้สิทธิ์รับค่าติดตั้ง": "Apply setup access",
    "ส่งค่าตอนติดตั้งครั้งแรก": "Share initial setup settings",
    "กำลังอ่านยอดรายเครื่อง…": "Loading printer usage…",
    "กำลังอ่านข้อมูลผู้ใช้…": "Loading user data…",
    "กำลังอ่านรายละเอียดมิเตอร์…": "Loading meter details…",
    "กำลังเตรียมไฟล์ Excel…": "Preparing Excel file…",
    "เปิด Web Report ให้เครื่องอื่นใน LAN": "Enable Web Report for other LAN computers",
    "คำนวณใหม่จากประวัติราคา": "Recalculate price",
    "คำนวณใหม่ตามวันที่": "Recalculate period",
    "ตรวจและแก้ยอด": "Review amount",
    "คำนวณรายการที่เลือกใหม่จากราคาตามวันบังคับใช้": "Recalculate the selected entry using its dated prices.",
    "ตรวจรายการและคำนวณราคาใหม่ตามช่วงวันที่ที่เลือก": "Review entries and recalculate prices for a selected date range.",
    "ตรวจหลักฐานและกรอกยอดแก้ไขของรายการที่เลือก": "Review evidence and enter corrected amounts for the selected entry.",
    "คืนค่า Parser": "Restore parser defaults",
    "ช่วงรายงาน": "Report period",
    "วันที่สิ้นสุด": "End date",
    "วันที่เริ่มต้น": "Start date",
    "ตรวจสถานะอีกครั้ง": "Check status again",
    "การอ่านบนคอมนี้: ไม่มีงานอ่านอยู่": "Reading on this computer: idle",
    "ผู้อ่านร่วม: ยังไม่ได้เชื่อมต่อบริการสมาชิก": "Shared reader: membership service is not connected",
    "รอยืนยันรับ = ยังไม่มีหลักฐานว่าคอมปลายทางบันทึกแล้ว · สถานะรับประวัติไม่ใช่สถานะการตั้งค่าหรือผู้อ่านร่วม": "Awaiting acknowledgement means there is no proof that the destination saved the data. History, settings and shared-reader states are separate.",
    "ยังไม่มีสมาชิกที่ยืนยันการเชื่อมต่อ · ไม่ได้หมายความว่าไม่มีคอมอื่นในเครือข่าย": "No verified member connections yet. This does not mean there are no other computers on the network.",
    "จัดการ Database, Backup, Log, Parser Mapping และรายงานผ่าน LAN · รายการที่ลบหรือรีเซ็ตข้อมูลจะสำรองข้อมูลและขอยืนยันก่อนเสมอ": "Manage databases, backups, logs, parser mappings and LAN reports. Delete and reset actions create a backup and ask for confirmation.",
    "ลบเครื่องพิมพ์ ราคา ประวัติ Parser override และสถานะ Registration แล้วกลับไป Setup Wizard": "Remove printers, pricing, history, parser overrides and registration, then return to the setup wizard.",
    "สำรองและลบ Parser Profile ที่ปรับแต่งไว้ · ไม่ลบ Database": "Back up and remove customized parser profiles. The database is preserved.",
    "เริ่มตั้งค่าใหม่": "Restart setup",
    "เริ่มติดตั้งและตั้งค่าใหม่ทั้งหมด": "Restart installation and setup",
    "แสดงชื่อ Counter และค่าตามที่เครื่องส่งมาโดยตรง · ไม่ Map กระดาษ ไม่เปลี่ยนชื่อ และไม่เดาค่าที่เครื่องไม่ได้ส่ง": "Shows counter names and values exactly as reported by the printer. Paper categories and unavailable values are not inferred."
})

_EN.update({
    "Excel มีรายงานรายเครื่อง Users รายวัน และรายละเอียด Legacy พร้อมหมายเหตุเมื่อมีฉบับแก้ไข": "Excel includes printer, user and daily reports, Legacy details and correction remarks.",
    "การยืนยันเป็นการเปลี่ยนฐานของ Slot ร่วมกันทั้งระบบ และจะบันทึกประวัติกับรายการรอส่งให้สมาชิกพร้อมกัน การบันทึกบนคอมนี้ยังไม่ยืนยันว่าคอมอื่นได้รับแล้ว": "Confirmation records the shared slot baseline, its history and pending delivery to verified members. A local save is not proof that another computer received it.",
    "ฐานนี้ใช้รักษายอดสะสมของ Slot เมื่อเปลี่ยนเครื่องหรือรีเซ็ตมิเตอร์ ตรวจ Serial และค่าที่อ่านได้ก่อนยืนยัน": "This baseline preserves the slot total when a printer is replaced or reset. Check the serial and readings before confirming.",
    "ดูเฉพาะผล Web ที่บันทึกแล้ว เริ่มนับจากจุดแรกในช่วงที่เลือก · นี่คือการตรวจหลักฐาน ยังไม่เปลี่ยนยอดเรียกเก็บหรือยืนยันฐานหลัง reset": "View saved Web readings from the first point in the selected period. Inspecting evidence does not change billing or confirm a reset baseline.",
    "ตรวจตัวนับเครื่องทั้งหมดและยอดรวมเดิม ใช้ราคาและส่วนลดที่บันทึกไว้ ไม่คิดเงินจากกราฟเฉลี่ย ยืนยันแล้วจะเก็บต้นฉบับและคิวส่งฉบับแก้ไข สมาชิกที่เชื่อมต่อและยืนยันสิทธิ์แล้วจึงรับได้ ดูรายการรอยืนยันรับได้ที่การตั้งค่าเครือข่าย": "Review printer counters and original totals using the recorded prices and discount. The averaged graph is not billed. Confirmation preserves the original and queues the correction for connected, verified members. Check pending acknowledgements in Network settings.",
    "การรับค่าเริ่มต้นไม่คัดลอกตัวตนของอีกคอม ตรวจสถานะการเชื่อมสมาชิกและคิว Sync ในการตั้งค่าเครือข่าย": "Initial setup does not copy another computer's identity. Check member connections and synchronization queues in Network settings.",
    "ตรวจสอบ Parser Mapping": "Review parser mapping",
    "คำนวณรายละเอียดจากผล Web ในฐาน Slot นี้ พร้อมฉบับแก้ไขและหมายเหตุ เก็บต้นฉบับในฐานข้อมูลและ Archive ไว้ ยอดเงินตรวจแก้แยกผ่านหน้าการแบ่งยอดหรือรอบบิล ฉบับแก้ไขจะเข้าคิวส่งให้สมาชิกที่ยืนยันสิทธิ์แล้ว": "Recalculate details from Web evidence in this slot epoch, including corrections and remarks. Originals remain in the database and archive. Review monetary corrections separately in billing.",
    "ระบุเหตุผลแล้วตรวจค่าที่บันทึกจากเครื่องพิมพ์": "Enter a reason, then review saved printer readings.",
    "รายงานเรียกเก็บเดิมและรายการมิเตอร์ที่ยังรอตรวจสอบจะไม่ถูกอนุมัติจากการยืนยันฐานนี้": "Confirming this baseline does not approve existing invoices or pending meter reviews.",
    "เปรียบเทียบชื่อ Counter ที่เครื่องส่งจริงกับช่องที่จะบันทึกใน Database · การแก้ไขมีผลกับการอ่านครั้งถัดไปเท่านั้น และไม่แก้ Raw Data, ประวัติ หรือ Billing เดิม": "Compare printer counter names with database fields. Changes apply to future reads only; existing raw data, history and billing are preserved.",
    "เลือกช่วงวันที่ใช้งาน แล้วตรวจยอดก่อนยืนยัน": "Choose usage dates and review amounts before confirming.",
    "เลือกช่วงเวลาที่ต้องการ Export": "Choose the period to export",
    "เลือกตรวจรายการก่อนยืนยัน · ใช้เฉพาะวันที่ปิดแล้วและฐาน Slot ที่ยืนยันแล้ว": "Review entries before confirming. Only closed days and confirmed slot baselines are eligible.",
    "เลือกเครื่อง": "Choose printer",
    "ใช้ราคาตามวันบังคับใช้ เลือกใช้ส่วนลดและวันตัดรอบปัจจุบันได้ ตรวจรายการก่อนยืนยัน ระบบสร้างรายการแก้ไขพร้อมประวัติบนคอมนี้ โดยเก็บรายการเดิมไว้": "Use dated prices, optionally with the current discount and billing day. Review before confirming. Corrections and history are saved locally while originals are preserved.",
    "อ่านหมายเหตุเต็ม": "Read full remarks",
    "เลือกช่วงแล้วกดเรียกดูข้อมูล": "Choose dates and load evidence",
    "กำลังเรียกหลักฐาน Web…": "Loading Web evidence…",
    "กรุณาตรวจค่าล่าสุดก่อนยืนยัน": "Review the latest readings before confirming.",
    "ยังไม่มีช่วงอ่านให้คำนวณ · ต้องมีผล Web อย่างน้อยสองครั้ง": "No usage interval yet. At least two Web readings are required."
})

_MONTHS = {
    "ม.ค.": "Jan", "ก.พ.": "Feb", "มี.ค.": "Mar", "เม.ย.": "Apr",
    "พ.ค.": "May", "มิ.ย.": "Jun", "ก.ค.": "Jul", "ส.ค.": "Aug",
    "ก.ย.": "Sep", "ต.ค.": "Oct", "พ.ย.": "Nov", "ธ.ค.": "Dec",
}


_LEGACY_REPLACEMENTS = {**_PHRASES, **_MONTHS}
_LEGACY_PHRASE_PATTERN = re.compile(
    r"(?<![\u0e00-\u0e7f])(?:"
    + "|".join(re.escape(source) for source in sorted(_LEGACY_REPLACEMENTS, key=len, reverse=True))
    + r")(?![\u0e00-\u0e7f])"
)


def translate_text(text: str) -> str:
    if _language != ENGLISH or not text:
        return text
    if text in _EN:
        return _EN[text]
    if text in _PHRASES:
        return _PHRASES[text]
    templates = (
        (r"SNMP ทุก (\d+(?:\.\d+)?) นาที", "SNMP every {0} minutes"),
        (r"Web ทุก (\d+(?:\.\d+)?) นาทีเมื่อถึงรอบอ่าน", "Web every {0} minutes when a reading is due"),
        (r"Web เมื่อมิเตอร์เปลี่ยน · ห่างอย่างน้อย (\d+(?:\.\d+)?) นาที", "Web on meter change · At least {0} minutes between readings"),
        (r"พบ Raw Counter (\d+) รายการ · ยังไม่มีข้อมูล กรุณากดอ่าน / ทดสอบอีกครั้ง", "Raw counters: {0}. No readings yet. Read or test the printer again."),
        (r"ตัวนับที่เลือก: (.+) · เครื่องพิมพ์", "Selected counter: {0} · Printer"),
        (r"ช่วงที่เลือก (\d+) วัน", "Selected period {0} days"),
        (r"เครื่องที่มีการใช้งาน (.+) เครื่อง · Scan (.+) หน้า", "Active printers {0} · Scan {1} pages"),
        (r"การตั้งค่ารอตรวจ (\d+) รายการ", "Settings awaiting review: {0}"),
        (r"กำลังสร้างรายงานผู้ใช้ (\d+)/(\d+) คน…", "Creating user report {0}/{1} users…"),
    )
    for pattern, template in templates:
        match = re.fullmatch(pattern, text)
        if match:
            return template.format(*match.groups())
    if "\n" in text:
        return "\n".join(translate_text(line) for line in text.split("\n"))
    # One compiled pass avoids hundreds of regex calls for each label/timer
    # update. Boundaries still protect syllables inside Thai words.
    translated = _LEGACY_PHRASE_PATTERN.sub(lambda match: _LEGACY_REPLACEMENTS[match.group()], text)
    # Dynamic overview messages contain changing numbers, so translate their
    # stable grammatical parts without touching printer names or other data.
    translated = re.sub(r"ยืนยันแล้ว(?=\s)", "Confirmed", translated)
    translated = re.sub(r"ยืนยัน(?=\s*[+~0-9])", "Posted", translated)
    translated = re.sub(r"วันนี้(?=\s*[+~0-9])", "Today", translated)
    translated = re.sub(r"รวม(?=\s*[+~0-9])", "Total", translated)
    translated = re.sub(r"(?<=\d)\s*หน้า\b", " pages", translated)
    translated = re.sub(r"(?<=\d)\s*เครื่อง\b", " printers", translated)
    translated = re.sub(r"(?<=\d)\s*รายการ\b", " items", translated)
    translated = re.sub(r"(?<=\d)\s*จุด\b", " checks", translated)
    translated = re.sub(r"(?<=\d)\s*ช่วง\b", " windows", translated)
    translated = re.sub(r"(?<=\d)\s*วัน\b", " days", translated)
    translated = re.sub(r"(?<=\d)\s*นาที", " minutes", translated)
    translated = translated.replace("แผ่น", "sheets")
    return translated


def _property_source(
    widget: QWidget,
    text: str,
    *,
    source_property: str,
    rendered_property: str,
) -> str:
    saved = widget.property(source_property)
    rendered = widget.property(rendered_property)
    # Capture a newly generated Thai message, but never replace the canonical
    # source with an already translated English rendering. A value different
    # from our last rendering is application-generated dynamic text (for
    # example STEP 2 / 3) and becomes the new canonical source.
    if (
        saved is None
        or (rendered is not None and text != str(rendered))
        or any("\u0e00" <= char <= "\u0e7f" for char in text)
    ):
        widget.setProperty(source_property, text)
        return text
    return str(saved)


def _source(widget: QWidget, text: str) -> str:
    return _property_source(
        widget,
        text,
        source_property="i18n_source_text",
        rendered_property="i18n_rendered_text",
    )


def apply_language(root: QWidget) -> None:
    """Translate existing widgets recursively, including tables and tabs."""
    # Qt defers destruction for chart/table children.  A wrapper can therefore
    # still be returned by ``findChildren`` after its C++ object is gone; even
    # calling ``getattr`` on that wrapper may crash the process.
    widgets_with_properties = []
    for widget in (root, *root.findChildren(QWidget)):
        if sip.isdeleted(widget):
            continue
        widget_type = type(widget)
        # Qt creates implementation children for views and calendars
        # (headers, scrollbars, tool buttons and anonymous viewports). Their
        # wrappers can outlive the C++ object on Windows even while
        # sip.isdeleted() still reports False. Only visit application-defined
        # widgets and Qt widget types to which this app assigns translatable
        # text, accessibility metadata or tooltips.
        if (
            widget_type.__module__.startswith("PyQt6.")
            and widget_type.__name__ not in _TRANSLATABLE_QT_WIDGET_TYPES
        ):
            continue
        try:
            properties = (
                widget.accessibleName(),
                widget.accessibleDescription(),
                widget.toolTip(),
            )
        except (RuntimeError, SystemError):
            # A deferred Qt delete can invalidate chart/table child wrappers
            # between findChildren() and property access on Windows.
            continue
        widgets_with_properties.append((widget, properties))

    for widget, properties in widgets_with_properties:
        if sip.isdeleted(widget):
            continue
        if widget.property("i18n_data"):
            continue
        if isinstance(widget, (QLabel, QAbstractButton, QGroupBox)):
            original = _source(widget, widget.text())
            rendered = original if _language == THAI else translate_text(original)
            widget.setText(rendered)
            widget.setProperty("i18n_rendered_text", rendered)

        for source_property, rendered_property, current, setter in (
            (
                "i18n_accessible_name",
                "i18n_rendered_accessible_name",
                properties[0],
                widget.setAccessibleName,
            ),
            (
                "i18n_accessible_description",
                "i18n_rendered_accessible_description",
                properties[1],
                widget.setAccessibleDescription,
            ),
            (
                "i18n_tooltip",
                "i18n_rendered_tooltip",
                properties[2],
                widget.setToolTip,
            ),
        ):
            if not current:
                continue
            if sip.isdeleted(widget):
                break
            original = _property_source(
                widget,
                current,
                source_property=source_property,
                rendered_property=rendered_property,
            )
            rendered = original if _language == THAI else translate_text(original)
            setter(rendered)
            widget.setProperty(rendered_property, rendered)

        if isinstance(widget, QTabWidget):
            for index in range(widget.count()):
                page = widget.widget(index)
                current = widget.tabText(index)
                original = _property_source(page, current, source_property="i18n_tab_title",
                                            rendered_property="i18n_tab_rendered")
                rendered = original if _language == THAI else translate_text(original)
                widget.setTabText(index, rendered)
                page.setProperty("i18n_tab_rendered", rendered)

        if isinstance(widget, QComboBox):
            for index in range(widget.count()):
                if not widget.property("i18n_items") and not widget.itemData(index, ITEM_TRANSLATABLE_ROLE):
                    continue
                original = widget.itemData(index, _ITEM_SOURCE_ROLE)
                current = widget.itemText(index)
                if original is None or any("\u0e00" <= char <= "\u0e7f" for char in current):
                    original = current
                    widget.setItemData(index, original, _ITEM_SOURCE_ROLE)
                widget.setItemText(index, str(original) if _language == THAI else translate_text(str(original)))

        if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            original = widget.property("i18n_spin_suffix")
            current = widget.suffix()
            if original is None or any("\u0e00" <= char <= "\u0e7f" for char in current):
                original = current
                widget.setProperty("i18n_spin_suffix", original)
            widget.setSuffix(str(original) if _language == THAI else translate_text(str(original)))

        if isinstance(widget, (QLineEdit, QPlainTextEdit)):
            original = widget.property("i18n_placeholder")
            current = widget.placeholderText()
            if original is None or any("\u0e00" <= char <= "\u0e7f" for char in current):
                original = current
                widget.setProperty("i18n_placeholder", original)
            widget.setPlaceholderText(
                str(original) if _language == THAI else translate_text(str(original))
            )

        if isinstance(widget, QTableWidget):
            for column in range(widget.columnCount()):
                item = widget.horizontalHeaderItem(column)
                if item is not None:
                    original = item.data(_ITEM_SOURCE_ROLE)
                    if original is None or any("\u0e00" <= char <= "\u0e7f" for char in item.text()):
                        original = item.text()
                        item.setData(_ITEM_SOURCE_ROLE, original)
                    item.setText(str(original) if _language == THAI else translate_text(str(original)))
            for row in range(widget.rowCount()):
                for column in range(widget.columnCount()):
                    item = widget.item(row, column)
                    if item is None:
                        continue
                    if not item.data(ITEM_TRANSLATABLE_ROLE):
                        continue
                    previous = item.text()
                    original = item.data(_ITEM_SOURCE_ROLE)
                    if original is None or any("\u0e00" <= char <= "\u0e7f" for char in item.text()):
                        original = item.text()
                        item.setData(_ITEM_SOURCE_ROLE, original)
                    rendered = str(original) if _language == THAI else translate_text(str(original))
                    item.setText(rendered)
                    if item.toolTip() in (previous, str(original)):
                        item.setToolTip(rendered)

    title = root.windowTitle()
    if title:
        original = root.property("i18n_window_title")
        if original is None or any("\u0e00" <= char <= "\u0e7f" for char in title):
            original = title
            root.setProperty("i18n_window_title", original)
        root.setWindowTitle(str(original) if _language == THAI else translate_text(str(original)))

    for widget, _properties in widgets_with_properties:
        if sip.isdeleted(widget):
            continue
        # Resolve the optional hook on the Python class.  Looking it up on a
        # QWidget instance may invoke Qt's dynamic attribute bridge and touch
        # a child queued for deletion while report charts are being rebuilt.
        hook = getattr(type(widget), "_apply_i18n_visibility", None)
        if callable(hook):
            hook(widget, _language)
