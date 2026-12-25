"""Convert screen-local Qt coordinates to physical pixels used by Windows and MSS."""

from dataclasses import dataclass
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QGuiApplication


@dataclass(frozen=True)
class Monitor:
    screen: object
    pixels: QRect
    scale: float

    def point(self, local):
        return self.pixels.topLeft() + QPoint(
            round(local.x() * self.scale), round(local.y() * self.scale)
        )

    def physical(self, rect):
        """Map a screen-local Qt selection using its exclusive right/bottom edges."""
        x, y, w, h = rect.getRect()
        start = self.point(QPoint(x, y))
        end = self.point(QPoint(x + w, y + h))
        return QRect(
            start.x(), start.y(), end.x() - start.x(), end.y() - start.y()
        ).intersected(self.pixels)

    def local(self, rect):
        # Convert both edges to avoid accumulating fractional rounding at seams.
        x, y, w, h = rect.getRect()
        x -= self.pixels.x()
        y -= self.pixels.y()
        l, t = round(x / self.scale), round(y / self.scale)
        return QRect(
            l, t, round((x + w) / self.scale) - l, round((y + h) / self.scale) - t
        )


def monitors():
    import mss

    with mss.MSS() as capture:
        physical = {
            (m["left"], m["top"]): QRect(m["left"], m["top"], m["width"], m["height"])
            for m in capture.monitors[1:]
        }
    result = []
    for screen in QGuiApplication.screens():
        # Qt on Windows scales screen sizes, leaving the native origins unchanged.
        g = screen.geometry()
        d = screen.devicePixelRatio()
        rect = physical.get(
            (g.x(), g.y()),
            QRect(g.x(), g.y(), round(g.width() * d), round(g.height() * d)),
        )
        result.append(Monitor(screen, rect, d))
    return result


def anchor(rect, displays):
    def area(m):
        clipped = m.pixels.intersected(rect)
        return clipped.width() * clipped.height()

    return max(displays, key=area)
