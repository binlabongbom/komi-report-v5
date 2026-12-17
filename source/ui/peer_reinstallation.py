"""Team-assisted clean reinstallation; never pretend to restore a lost key."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QLineEdit, QVBoxLayout

from database import get_db_path
from i18n import tr
from ui.counter_review import plain
from ui.resource_cleanup import close_executor_with
from widgets import btn


class PeerReinstallationDialog(QDialog):
    def __init__(self, parent=None, *, enrollment_config=None, return_to=None):
        super().__init__(parent)
        self.enrollment_config = enrollment_config
        self.returning = return_to is not None
        self.source = Path(get_db_path()).resolve()
        self.future = self.target = None
        self.setWindowTitle(tr('เริ่มสมาชิกใหม่โดยเก็บฐานเดิม', 'Start a new member and keep the old database'))
        self.setMinimumSize(640,420)
        layout = QVBoxLayout(self)
        if self.returning:
            self.setWindowTitle(tr('กลับไปใช้ฐานเดิม', 'Return to the previous database'))
            layout.addWidget(plain(tr(
                'เมื่อยืนยัน โปรแกรมจะปิด เปิดอีกครั้งเพื่อใช้ฐานเดิม ทั้งสองไฟล์จะยังอยู่ครบ',
                'Confirm to close the app. Reopen it to use the previous database. Both files are kept.')))
        elif enrollment_config is not None:
            layout.addWidget(plain(tr(
                'ใช้เมื่อต้องการเข้ากลุ่มอื่นเป็นสมาชิกใหม่เท่านั้น ฐานเดิมและประวัติยังอยู่ที่เดิม '
                'ฐานใหม่จะไม่รับประวัติ ตัวตน หรือสิทธิ์ลงทะเบียนเดิม ต้องตั้งค่าและลงทะเบียนตามปกติ\n\n'
                'เลือกชื่อไฟล์ที่ยังไม่มีอยู่ แล้วสร้างฐานว่าง เมื่อยืนยันให้ใช้ฐานใหม่ ให้เปิดโปรแกรมอีกครั้ง '
                'หากต้องการย้อนกลับ ให้กด “กลับไปใช้ฐานเดิม” ที่หน้าองค์กรก่อนบันทึกการตั้งค่า',
                'Use only to join another group as a new member. The original database and history stay in place. '
                'The new database starts without the old history, identity or registration. Normal setup and registration are required.\n\n'
                'Create a separate file, confirm the switch and reopen the app. To undo, choose Return to the previous database '
                'on the Organization page before saving setup.')))
        else:
            layout.addWidget(plain(tr(
                'ใช้เมื่อทีมติดตั้งยืนยันว่ากู้กุญแจเดิมไม่ได้ จะสร้างฐานว่างอีกไฟล์และเริ่ม Wizard ใหม่เมื่อเปิดโปรแกรมครั้งถัดไป ฐานเดิมและ Archive ยังอยู่ครบ แต่ประวัติเดิมจะไม่ถูกนำเข้าฐานใหม่อัตโนมัติ\n\nเครื่องในกลุ่มเดิมเปิดรับสมาชิกไว้ตลอด ถ้าไม่พบกลุ่ม ให้ทีมติดตั้งค้นซ้ำหรือกรอก IP เครื่องที่แชร์ การลงทะเบียน Host ของการติดตั้งใหม่ยังเป็นขั้นตอนปกติ',
            'Use after the installation team confirms the original key cannot be restored. Create a separate empty database and run the Wizard on next launch. The old database and archives remain intact; old history is not automatically merged.\n\nExisting computers keep joining enabled. If the group is not found, the installation team can retry discovery or enter its IP. Normal Host registration still applies to the new installation.')))
        layout.addWidget(plain(str(self.source)))
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        layout.addWidget(self.path)
        choose = btn(tr('เลือกชื่อฐานข้อมูลใหม่', 'Choose a new database filename'), 'outline')
        choose.clicked.connect(self.choose)
        layout.addWidget(choose)
        self.status = plain('')
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('ยกเลิก','Cancel'))
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText(tr('สร้างฐานใหม่', 'Create new database'))
        self.ok.setEnabled(False)
        if self.returning:
            self.target = return_to
            self.path.setText(str(return_to))
            choose.hide()
            self.ok.setText(tr('ใช้ฐานเดิมและปิดโปรแกรม', 'Use previous database and close'))
            self.ok.setEnabled(True)
        self.ok.setAutoDefault(False)
        if self.enrollment_config is not None:
            self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.run)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix='komi-new-installation')
        close_executor_with(self, self.pool)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.collect)

    def choose(self):
        if self.future is not None or self.target is not None:
            return
        path,_ = QFileDialog.getSaveFileName(self,tr('ฐานใหม่','New database'),str(self.source.with_name('KOMI_Report_new.db')),'SQLite (*.db)')
        if path:
            self.path.setText(path)
            self.ok.setEnabled(True)

    def run(self):
        if self.future is not None or self.result() == QDialog.DialogCode.Accepted:
            return
        if self.target is not None:
            from runtime_config import save_runtime_database_path
            try:
                if self.enrollment_config is None:
                    save_runtime_database_path(self.target)
                else:
                    from services.peer_reinstallation import select_enrollment_database

                    select_enrollment_database(self.source, self.target, self.enrollment_config,
                                               returning=self.returning)
            except Exception as error:
                self.status.setText(str(error))
                return
            self.accept()
            QApplication.instance().quit()
            return
        from services.peer_reinstallation import create_clean_database
        self.ok.setEnabled(False)
        self.future = self.pool.submit(create_clean_database,self.source,Path(self.path.text()))
        self.timer.start()

    def collect(self):
        if not self.future.done():
            return
        self.timer.stop()
        future,self.future = self.future,None
        try:
            self.target = future.result()
        except Exception as error:
            self.status.setText(str(error))
        else:
            self.status.setText(tr('สร้างฐานว่างแล้ว ยืนยันเพื่อปิดโปรแกรม จากนั้นเปิดใหม่เพื่อเริ่ม Wizard ฐานเดิมยังเก็บอยู่ที่ตำแหน่งเดิม',
                'Empty database created. Confirm to close the app, then launch it again for the Wizard. The original database is preserved.'))
            self.ok.setText(tr('ใช้ฐานใหม่และปิดโปรแกรม', 'Use new database and close'))
            if self.enrollment_config is not None:
                self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setFocus()
        self.ok.setEnabled(True)

    def reject(self):
        if self.future is None:
            super().reject()
