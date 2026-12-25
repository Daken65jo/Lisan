import ctypes
import re
import time
import win32gui
from desktop import monitors, anchor
import win32con
from PySide6.QtCore import QObject, QTimer, QEvent, QPoint
from PySide6.QtCore import Qt, QRect, QPointF, Signal
from PySide6.QtGui import QColor, QPainter, QFont, QTextLayout, QTextOption
from PySide6.QtWidgets import QWidget

FLAGS = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint


WDA_EXCLUDEFROMCAPTURE = 0x11


class CaptureExcludedWindow(QWidget):
    excluded = False

    def exclude_capture(self):
        self.excluded = bool(
            ctypes.windll.user32.SetWindowDisplayAffinity(
                ctypes.c_void_p(int(self.winId())), WDA_EXCLUDEFROMCAPTURE
            )
        )

    def event(self, event):
        result = super().event(event)
        if (
            event.type() == QEvent.WinIdChange
            and self.testAttribute(Qt.WA_WState_Created)
            and self.windowHandle() is not None
        ):
            self.exclude_capture()
        return result

    def showEvent(self, event):
        super().showEvent(event)
        self.exclude_capture()


class ClickDismiss(QObject):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.poll)
        self.previous = set()

    @staticmethod
    def pressed():
        state = ctypes.windll.user32.GetAsyncKeyState
        return {vk for vk in (0x01, 0x02, 0x20, 0x0D, 0x1B) if state(vk) & 0x8000}

    def start(self):
        if not self.timer.isActive():
            self.previous = self.pressed()
            self.ready_at = time.monotonic() + 0.250
            self.timer.start()

    def stop(self):
        self.timer.stop()
        self.previous.clear()

    def poll(self):
        if not self.timer.isActive():
            return
        current = self.pressed()
        rising = current - self.previous
        self.previous = current
        if rising and time.monotonic() >= self.ready_at:
            self.stop()
            self.clicked.emit()


class Snip(QWidget):
    selected = Signal(object)

    def __init__(self, screen, root=None, monitor=None):
        super().__init__(None, FLAGS)
        self.root = root or self
        if root is None:
            self.displays = monitors()
            self.windows = [self]
            self.start = None
            self.selection = QRect()
            self.finished = False
            monitor = next(m for m in self.displays if m.screen == screen)
        self.monitor = monitor
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CrossCursor)
        self.box = QRect()
        if root is None:
            for m in self.displays:
                if m != monitor:
                    self.windows.append(Snip(m.screen, self, m))
        self.show()
        if root is None:
            self.activateWindow()
            self.raise_()
            self.grabKeyboard()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(6, 10, 18, 90))
        p.setPen(Qt.white)
        p.drawText(
            self.rect().adjusted(0, 35, 0, 0),
            Qt.AlignHCenter | Qt.AlignTop,
            "اسحب لتحديد المنطقة  •  اضغط Esc للإلغاء",
        )
        if self.box.isValid():
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            p.fillRect(self.box, Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.setPen(QColor("#54f4cf"))
            p.drawRect(self.box)
        p.end()

    def physical(self, e):
        point = e.position().toPoint()
        if self.rect().contains(point):
            return self.monitor.point(point)
        # During mouse grab Qt can extrapolate one monitor's scale onto a neighbour.
        return QPoint(*win32gui.GetCursorPos())

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.root.start = self.physical(e)
            self.root.start_window = self
            self.root.start_local = e.position().toPoint()
        else:
            self.root.finish(None)

    def mouseMoveEvent(self, e):
        root = self.root
        if root.start is None:
            return
        local = e.position().toPoint()
        if self is root.start_window and self.rect().contains(local):
            root.selection = self.monitor.physical(
                QRect(root.start_local, local).normalized()
            )
        else:
            root.selection = QRect(root.start, self.physical(e)).normalized()
        for window in root.windows:
            window.box = window.monitor.local(root.selection).intersected(window.rect())
            window.update()

    def mouseReleaseEvent(self, e):
        if self.root.start is not None:
            self.mouseMoveEvent(e)
            b = self.root.selection
            self.root.finish(b if b.width() >= 24 and b.height() >= 14 else None)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.root.finish(None)

    def finish(self, box):
        if self.finished:
            return
        self.finished = True
        self.releaseKeyboard()
        for window in self.windows:
            window.hide()
            window.deleteLater()
        self.windows.clear()
        self.selected.emit(box)


def layout_text(text, size, width):
    font = QFont()
    font.setFamilies(["Segoe UI", "Cairo", "Tajawal", "Tahoma"])
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold)
    text = re.sub(
        r"(?<!\w)(?:[+-]?\d+(?:[.,]\d+)*%?|\[[A-Za-z0-9 +]+\]|[A-Za-z]+(?:\+[A-Za-z]+)*)",
        lambda m: "\u2066" + m[0] + "\u2069",
        text,
    )
    layout = QTextLayout(text, font)
    option = QTextOption(Qt.AlignRight)
    option.setTextDirection(Qt.RightToLeft)
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    height = 0
    while (line := layout.createLine()).isValid():
        line.setLineWidth(width)
        line.setPosition(QPointF(0, height))
        height += line.height() + size * 0.13
    layout.endLayout()
    return layout, int(height + 1)


class Overlay(CaptureExcludedWindow):
    def __init__(self):
        super().__init__(
            None, FLAGS | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.cards = []
        self.keep_top = QTimer(self)
        self.keep_top.timeout.connect(self.topmost)

    def topmost(self):
        hwnd = int(self.winId())
        style = win32gui.GetWindowLong(hwnd, -20)
        required = (
            win32con.WS_EX_NOACTIVATE
            | win32con.WS_EX_LAYERED
            | win32con.WS_EX_TRANSPARENT
        )
        if style & required != required:
            win32gui.SetWindowLong(hwnd, -20, style | required)
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOPMOST,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )

    def hideEvent(self, event):
        self.keep_top.stop()
        super().hideEvent(event)

    def display(self, screen, items, size, alpha, full):
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self.cards = []
        for box, text in items:
            if full:
                rect = box.intersected(self.rect())
                if rect.isEmpty():
                    continue
                pad = min(6, rect.width() // 10)
                width = max(1, rect.width() - 2 * pad)
                for px in range(size, 5, -1):
                    layout, h = layout_text(text, px, width)
                    if h <= rect.height():
                        break
                scale = min(1.0, rect.height() / h)
                offset = QPointF(
                    rect.right() + 1 - pad - width * scale,
                    rect.y() + (rect.height() - h * scale) / 2,
                )
            else:
                w = min(self.width() - 12, max(box.width(), 240))
                layout, h = layout_text(text, size, w - 24)
                rect = QRect(box.x(), box.y(), w, h + 14)
                rect.moveLeft(max(5, min(rect.x(), self.width() - w - 5)))
                rect.moveTop(max(5, min(rect.y(), self.height() - rect.height() - 5)))
                offset = QPointF(rect.x() + 12, rect.y() + 7)
                scale = 1
            self.cards.append((rect, layout, offset, scale))
        self.bg = QColor(15, 17, 23, round(alpha * 2.55))
        self.show()
        self.topmost()
        self.keep_top.start(1200)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for rect, layout, offset, scale in self.cards:
            p.setPen(Qt.NoPen)
            for n in (4, 2):
                p.setBrush(QColor(0, 0, 0, 34))
                p.drawRoundedRect(rect.adjusted(-n, 0, n, n), 12, 12)
            p.setPen(QColor(255, 255, 255, 44))
            p.setBrush(self.bg)
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(QColor("#fafbff"))
            p.save()
            p.setClipRect(rect)
            p.translate(offset)
            p.scale(scale, scale)
            layout.draw(p, QPointF())
            p.restore()
        p.end()


class DesktopOverlay:
    """One click-through window per display containing translated text."""

    def __init__(self):
        self.windows = []
        self.cards = []

    @property
    def excluded(self):
        return all(w.excluded for w in self.windows if w.isVisible())

    def isVisible(self):
        return any(w.isVisible() for w in self.windows)

    def hide(self):
        for window in self.windows:
            window.hide()

    def display(self, displays, items, size, alpha):
        grouped = {}
        for rect, text in items:
            target = anchor(rect, displays)
            grouped.setdefault(target.screen, []).append((target.local(rect), text))
        self.render(
            [(screen, cards, True) for screen, cards in grouped.items()], size, alpha
        )

    def render(self, groups, size, alpha):
        for index, (screen, cards, inplace) in enumerate(groups):
            if index == len(self.windows):
                self.windows.append(Overlay())
            self.windows[index].display(screen, cards, size, alpha, inplace)
        for window in self.windows[len(groups) :]:
            window.hide()
        self.cards = [
            card
            for window in self.windows
            if window.isVisible()
            for card in window.cards
        ]
