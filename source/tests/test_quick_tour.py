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
