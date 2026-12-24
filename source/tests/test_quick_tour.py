from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel
from ui.quick_tour import QuickTour, NOTICE, STEPS
from app import NavButton, SIDEBAR_NAV_ITEMS, SplashScreen


def test_notice():
    app = QApplication.instance() or QApplication([])
    splash = SplashScreen()
    splash.show()
    splash.set_message("กำลังโหลดข้อมูล...")
    notice = splash.findChild(QLabel, "usageNotice")
    assert notice.text() == NOTICE and notice.isVisible()
    assert notice.height() >= notice.heightForWidth(notice.width())
    print("splash", splash.width(), splash.height(), notice.width(), notice.height())
    splash.close()
    assert not splash.isVisible()


def test_tour(tmp_path):
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    nav = [NavButton(*row) for row in SIDEBAR_NAV_ITEMS]
    actions = []
    layout = QVBoxLayout(host)
    for button in nav:
        button.setFixedWidth(190)
        button.clicked.connect(lambda: actions.append(1))
        layout.addWidget(button)
    prefs = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    tour = QuickTour(host, nav, prefs)
    layout.addWidget(tour.help_button)
    layout.addStretch()
    tour.offer()
    assert tour.isHidden() and not prefs.allKeys()
    host.resize(1024, 700)
    host.show()
    app.processEvents()
    tour.offer()
    assert tour.isVisible() and not tour.back.isEnabled()
    tour.next.click()
    tour.back.click()
    assert tour.index == 0
    for i, (index, title, text) in enumerate(STEPS):
        host.resize(800 if i % 2 else 1200, 600)
        app.processEvents()
        assert host.rect().contains(tour.geometry())
        assert tour.index == i and tour.title.text() == title
        assert tour.body.height() >= tour.body.heightForWidth(tour.body.width())
        assert not prefs.allKeys()
        tour.next.click()
    assert tour.isHidden() and prefs.value(tour.KEY, False, type=bool)
    tour.offer()
    assert tour.isHidden()
    tour.help_button.click()
    assert tour.index == 0 and tour.isVisible()
    tour.skip.click()
    assert tour.isHidden() and not actions
    host.close()


def test_first_foreground_and_reopen(tmp_path):
    from app import MainWindow
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    nav = [NavButton(*row, parent=host) for row in SIDEBAR_NAV_ITEMS]
    for i, button in enumerate(nav):
        button.setGeometry(0, 60 + i * 48, 180, 44)
    preferences = QSettings(str(tmp_path / "local.ini"), QSettings.Format.IniFormat)
    host.quick_tour = tour = QuickTour(host, nav, preferences)
    tour.help_button.setParent(host)
    tour.help_button.move(0, 300)
    MainWindow._show_main_window(host)
    app.processEvents()
    assert tour.isVisible() and not preferences.allKeys()
    tour.next.click()
    assert "IP" in tour.body.text()
    assert nav[3].accessibleName() in tour.step.text()
    tour.skip.click()
    host.hide()
    MainWindow._show_main_window(host)
    app.processEvents()
    assert tour.isHidden()
    tour.help_button.click()
    assert tour.isVisible() and tour.index == 0
    host.close()


def test_tour_uses_the_active_language_without_restarting(tmp_path):
    from i18n import apply_language, set_language

    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.resize(880, 560)
    nav = [NavButton(*row, parent=host) for row in SIDEBAR_NAV_ITEMS]
    for i, button in enumerate(nav):
        button.setGeometry(0, 60 + i * 48, 180, 44)
    prefs = QSettings(str(tmp_path / "tour.ini"), QSettings.Format.IniFormat)
    tour = QuickTour(host, nav, prefs)
    tour.help_button.setParent(host)
    host.show()
    tour.offer()
    tour.next.click()
    assert "แก้ไข" in tour.body.text() and "IP" in tour.body.text()
    set_language("en")
    apply_language(host)
    tour.retranslate()
    assert tour.index == 1 and "Settings" in tour.step.text()
    assert "Edit" in tour.body.text() and "IP" in tour.body.text()
    assert tour.help_button.text() == "Quick guide" and tour.skip.text() == "Skip"
    for i in range(len(STEPS)):
        tour.go(i)
        app.processEvents()
        assert all(not any("\u0e00" <= c <= "\u0e7f" for c in label.text())
                   for label in (tour.step, tour.title, tour.body, tour.back, tour.next))
        assert tour.body.height() >= tour.body.heightForWidth(tour.body.width())
        assert host.rect().contains(tour.geometry())
    assert tour.next.text() == "Finish" and not prefs.allKeys()
    set_language("th")
    apply_language(host)
    tour.retranslate()
    assert tour.index == len(STEPS) - 1 and tour.next.text() == "เสร็จสิ้น"
    assert tour.title.text() == STEPS[-1][1] and not prefs.allKeys()
    host.close()


def test_splash_uses_saved_language_after_settings_load():
    from i18n import set_language

    app = QApplication.instance() or QApplication([])
    splash = SplashScreen()
    splash.show()
    set_language("en")
    splash.set_message("กำลังสร้างหน้าจอ...")
    app.processEvents()
    notice = splash.findChild(QLabel, "usageNotice")
    assert "billing" in notice.text() and "Building" in splash._msg_lbl.text()
    assert notice.height() >= notice.heightForWidth(notice.width())
    splash.close()
