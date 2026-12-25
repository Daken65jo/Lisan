import tempfile
from pathlib import Path
from hotkeys import parse_chord
from unittest.mock import patch
import ctypes
import time
from panel import Panel
from PySide6.QtWidgets import QPushButton
from PySide6.QtCore import Qt, QTimer, QSettings
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QLabel
import translate
from main import Controller

app = QApplication([])
app.setQuitOnLastWindowClosed(False)
app.setLayoutDirection(Qt.RightToLeft)
tmp = tempfile.TemporaryDirectory()
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tmp.name)
c = Controller(app)
assert len(c.keys.active) == 7 and c.timer.interval() == 350
buttons = [b for b in c.p.findChildren(QPushButton) if b.text() == "✕"]
assert len(buttons) == 7
assert c.p.edits[5].text() == "Alt+M"
buttons[5].click()
assert c.p.edits[5].text() == "" and len(c.keys.active) == 6
assert c.p.edits[5].placeholderText() == "غير معيّن"
assert Panel().edits[5].text() == ""

c.p.edits[5].setText("Alt+M")
c.action(8)
assert len(c.keys.active) == 7
assert Panel().edits[5].text() == "Alt+M"
print("Alt+M disabled, persisted and restored.")
translate.remote = lambda e, k, t: (
    ["تزداد قوة الهجوم بنسبة 15% عند الضغط على [E]"] * len(t)
)
translate.DB = Path(tmp.name) / "tmp.db"
label = QLabel(
    "Increase damage by 15%", None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
)
label.setStyleSheet("background:black;color:white;font: bold 33px 'Segoe UI';")
label.setGeometry(60, 100, 580, 90)
label.move(app.screenAt(QCursor.pos()).geometry().topLeft() + QPoint(60, 100))
label.show()


def select():
    assert c.snip
    QTest.mousePress(c.snip, Qt.LeftButton, pos=QPoint(60, 100))
    QTest.mouseRelease(c.snip, Qt.LeftButton, pos=QPoint(639, 189))


def hot(label):
    codes = parse_chord(label)
    held.update(codes)
    c.keys.poll()
    held.difference_update(codes)
    c.keys.poll()


stage = "initial"
held = {1}
mouse = patch.object(
    ctypes.windll.user32,
    "GetAsyncKeyState",
    side_effect=lambda key: 0x8000 if key in held else 0,
)


def check(*args):
    global saved_region, stage, cards
    if stage == "initial":
        assert c.overlay.isVisible() and c.auto and not c.vision.native_failed
        saved_region = c.region
        cards = c.overlay.cards
        token = c.generation
        c.action(10)
        assert c.p.isVisible() and c.auto and c.timer.isActive()
        c.action(10)
        assert (
            not c.p.isVisible() and c.generation == token and c.overlay.cards is cards
        )
        stage = "animated"
        label.setStyleSheet(
            "background:#474747;color:white;font: bold 33px 'Segoe UI';padding-left:5px;"
        )
    elif stage == "animated":
        assert c.overlay.isVisible() and c.overlay.cards is cards
        stage = "blank"
        label.setText("")
    elif stage == "blank":
        assert c.empty_count == 1 and c.overlay.isVisible() and c.overlay.cards is cards
        stage = "second_blank"
    elif stage == "second_blank":
        assert c.empty_count == 2 and c.overlay.isVisible() and c.overlay.cards is cards
        stage = "confirmed"
    elif stage == "confirmed":
        assert not c.overlay.isVisible() and c.auto
        print(
            "Background changed without redraw. Three empty OCR frames cleared the card."
        )
        c.stop()
        label.setText("Increase damage by 15%")
        c.p.place.setCurrentIndex(1)
        stage = "quick"
        hot("Alt+Q")
        QTimer.singleShot(180, select)
    elif stage == "quick":
        assert (
            c.quick
            and c.overlay.isVisible()
            and not c.auto
            and c.region == saved_region
        )
        assert c.poller.timer.isActive() and c.poller.timer.interval() == 30
        assert c.overlay.cards[0][0].x() >= 60 and c.overlay.cards[0][0].y() >= 100
        assert 0 < c.poller.ready_at - time.monotonic() <= 0.250
        QTimer.singleShot(450, release)
    elif stage == "full":
        assert c.auto and c.overlay.isVisible() and len(c.overlay.cards) >= 2
        cards = c.overlay.cards
        stage = "full_motion"
        label.setStyleSheet(
            "background:black;color:white;font: bold 33px 'Segoe UI';padding-left:5px;"
        )
    elif stage == "full_motion":
        assert c.overlay.isVisible() and c.overlay.cards is cards
        print("Continuous full-screen OCR kept the existing cards.")
        hot("Alt+H")
        QTimer.singleShot(250, finish)


def release():
    assert c.poller.previous == held and c.overlay.isVisible()
    held.clear()
    QTimer.singleShot(90, press)


def press():
    assert not c.poller.previous and c.overlay.isVisible()
    held.add(2)
    QTimer.singleShot(100, verify_right)


def verify_right():
    assert not c.overlay.isVisible() and not c.poller.timer.isActive()
    held.clear()
    c.quick = True
    c.items = [(c.box, "اختبار")]
    c.refresh()
    QTimer.singleShot(100, verify_grace)


def verify_grace():
    assert c.poller.previous == held and c.overlay.isVisible()
    QTimer.singleShot(350, press_left)


def press_left():
    assert not c.poller.previous
    held.add(1)
    QTimer.singleShot(100, fullscreen)


def fullscreen():
    global stage
    assert not c.overlay.isVisible() and not c.poller.timer.isActive()
    print("Both buttons dismissed and stopped the timer after grace and release.")
    stage = "full"
    c.p.cont.setChecked(True)
    label.setGeometry(app.screenAt(QCursor.pos()).geometry())
    label.setAlignment(Qt.AlignCenter)
    label.setText("Critical Strike\nIncrease damage by 15%\n\n\n\nOpen inventory")
    QTimer.singleShot(250, lambda: hot("Alt+F"))


def finish():
    assert not c.overlay.isVisible()
    c.p.showMinimized()
    QTimer.singleShot(100, restore)


def restore():
    assert not c.p.isVisible()
    c.show()
    assert c.p.isVisible()
    app.exit(0)


mouse.start()
app.aboutToQuit.connect(mouse.stop)
c.done.connect(check)
c.p.hide()
QTimer.singleShot(300, lambda: hot("Alt+R"))
QTimer.singleShot(550, select)
QTimer.singleShot(15000, lambda: app.exit(1))
raise SystemExit(app.exec())
