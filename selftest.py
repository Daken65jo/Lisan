from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import ctypes

import mss
import numpy as np
from PySide6.QtCore import Qt, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
import win32gui
import translate
from hotkeys import Hotkeys
from panel import DEFAULT
from overlay import Overlay, Snip, layout_text
from vision import Vision, group


def test():
    a = QApplication([])
    a.setLayoutDirection(Qt.RightToLeft)
    keys = Hotkeys(print)
    keys.configure(DEFAULT)
    assert keys.timer.isActive() and keys.timer.interval() == 20
    for i in range(len(DEFAULT)):
        keys.disable(i)
        assert len(keys.active) == len(DEFAULT) - 1 - i
    assert not keys.timer.isActive()
    keys.close()
    print("Hotkey polling initialized and stopped.")
    sample = "تزداد قوة الهجوم بنسبة 15% عند الضغط على [E]"
    layout, h = layout_text(sample, 24, 500)
    assert (
        h > 20
        and layout.glyphRuns()
        and any(g.isRightToLeft() for g in layout.glyphRuns())
    )
    assert all(0 not in g.glyphIndexes() for g in layout.glyphRuns())
    screen = a.primaryScreen()
    box = QRect(80, 100, 640, 110)
    label = QLabel(
        "Increase damage by 15%", None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    )
    label.setAlignment(Qt.AlignCenter)
    label.setStyleSheet("background:#192130;color:white;font: bold 35px 'Segoe UI';")
    label.setGeometry(box.translated(screen.geometry().topLeft()))
    label.show()
    QTest.qWait(320)
    d = screen.devicePixelRatio()
    rect = (label.x(), label.y(), box.width(), box.height())
    rect = tuple(round(n * d) for n in rect)

    def grab():
        with mss.MSS() as s:
            return np.asarray(
                s.grab(dict(zip(["left", "top", "width", "height"], rect)))
            )[:, :, :3].copy()

    before = grab()

    def check_affinity(window, expected=0x11):
        affinity = ctypes.c_ulong()
        hwnd = ctypes.c_void_p(int(window.winId()))
        assert ctypes.windll.user32.GetWindowDisplayAffinity(
            hwnd, ctypes.byref(affinity)
        )
        assert affinity.value == expected
        if expected:
            assert window.excluded

    snip = Snip(screen)
    check_affinity(snip, 0)
    snip.finish(None)
    overlay = Overlay()
    check_affinity(overlay)
    overlay.show()
    check_affinity(overlay)
    overlay.hide()
    assert ctypes.windll.user32.SetWindowDisplayAffinity(
        ctypes.c_void_p(int(overlay.winId())), 0
    )
    overlay.display(screen, [(box, sample)], 24, 88, False)
    QTest.qWait(320)
    check_affinity(overlay)
    print("Verified normal selector and 0x11 on overlay creation, show and re-show.")
    style = win32gui.GetWindowLong(int(overlay.winId()), -20)
    print("Overlay style", hex(style), "capture exclusion", overlay.excluded)
    assert style & 0x8080028 == 0x8080028 and overlay.excluded
    after = grab()
    print("Capture mean delta", np.abs(before.astype(float) - after).mean())
    assert np.abs(before.astype(float) - after).mean() < 1
    v = Vision()
    blocks = v.scan(rect, True, True)
    print("Local OCR", ascii(blocks))
    assert blocks and "damage" in blocks[0][1].lower()
    assert v.scan(rect, True, False) == blocks
    name = QRect(260, 100, 86, 24)
    speech = QRect(70, 127, 480, 54)
    overlay.display(screen, [(name, "صنداي"), (speech, sample)], 24, 88, True)
    assert [card[0] for card in overlay.cards] == [name, speech]
    overlay.hide()
    label.hide()
    lines = [
        (260, 100, 86, 24, "Sunday"),
        (70, 127, 480, 24, "Come with me"),
        (80, 157, 460, 24, "to the city."),
    ]
    assert group(lines) == [
        ((260, 100, 86, 24), "Sunday"),
        ((70, 127, 480, 54), "Come with me to the city."),
    ]
    for other in [
        (0, 33, 200, 20, "Gap"),
        (0, 22, 200, 30, "Larger"),
        (70, 22, 200, 20, "Offset"),
    ]:
        assert len(group([(0, 0, 200, 20, "First line"), other])) == 2
    if "--online" in sys.argv:
        responses = []

        def record(response, **kw):
            responses.append(
                (response.url.split("?")[0], response.raw._connection.sock)
            )

        translate.session.hooks["response"].append(record)
        for words in [
            ["Welcome home", "Increase damage by 15%", "Open inventory"],
            ["Save game", "Load game"],
        ]:
            out = translate.free(words)
            assert len(out) == len(words) and all(
                any("\u0600" <= c <= "\u06ff" for c in v) for v in out
            )
        translate.session.hooks["response"].remove(record)
        assert len(responses) == 2 and all(
            url.startswith("https://translate.googleapis.com/") for url, _ in responses
        )
        assert responses[0][1] is not None and responses[0][1] is responses[1][1]
        print("Two Google batches, five blocks, one live socket.")
    with TemporaryDirectory() as temp:
        translate.DB = Path(temp) / "test.db"
        if "--online" not in sys.argv:
            translate.remote = lambda *args: [sample]
        args = (0, "", ["Increase damage by 15%"], lambda: None, lambda: False)
        result, hit = translate.translate(*args)
        assert not hit and any("\u0600" <= c <= "\u06ff" for c in result[0])
        assert translate.translate(*args) == (result, True)
        translate.clear()
    print("Arabic glyphs, OCR, grouping, cache and overlay passed.")


if __name__ == "__main__":
    test()
