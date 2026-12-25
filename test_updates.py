"""Windows regression tests. Close Lisan before running to release global shortcuts."""

import ctypes
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, call

import numpy as np
from PySide6.QtCore import Qt, QSettings, QPoint, QRect
from PySide6.QtWidgets import QApplication, QPushButton

from main import Controller, similar
from overlay import ClickDismiss
from panel import Panel
from vision import Vision


class Updates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setLayoutDirection(Qt.RightToLeft)
        cls.tmp = TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, cls.tmp.name)
        cls.c = Controller(cls.app)
        cls.c.warmup()

    @classmethod
    def tearDownClass(cls):
        cls.c.stop()
        cls.c.keys.close()
        cls.c.tray.hide()
        cls.c.p.hide()
        cls.tmp.cleanup()

    def setUp(self):
        self.c.stop()
        self.c.p.hide()

    def test_each_press_and_timer_cleanup(self):
        for vk in (1, 2, 32, 13, 27):
            with self.subTest(vk=vk), patch("overlay.time.monotonic") as clock:
                down = {vk}
                with patch.object(
                    ctypes.windll.user32,
                    "GetAsyncKeyState",
                    side_effect=lambda k: 0x8000 if k in down else 0,
                ) as state:
                    poller = ClickDismiss()
                    events = []
                    poller.clicked.connect(
                        lambda: events.append(poller.timer.isActive())
                    )
                    clock.return_value = 10
                    poller.start()
                    self.assertEqual(poller.previous, {vk})
                    self.assertEqual(poller.timer.interval(), 30)
                    down.clear()
                    poller.poll()
                    clock.return_value = 10.249
                    down.add(vk)
                    poller.poll()
                    clock.return_value = 10.250
                    poller.poll()
                    self.assertTrue(poller.timer.isActive())
                    down.remove(vk)
                    poller.poll()
                    self.assertFalse(events)
                    down.add(vk)
                    poller.poll()
                    self.assertEqual(events, [False])
                    state.reset_mock()
                    poller.poll()
                    state.assert_not_called()

    def test_independent_edges(self):
        with patch("overlay.time.monotonic") as clock:
            held = {1}
            with patch.object(
                ctypes.windll.user32,
                "GetAsyncKeyState",
                side_effect=lambda k: 0x8000 if k in held else 0,
            ):
                clock.return_value = 1
                poller = ClickDismiss()
                poller.start()
                clock.return_value = 1.3
                poller.poll()
                self.assertTrue(poller.timer.isActive())
                held.add(13)
                poller.poll()
                self.assertFalse(poller.timer.isActive())

    def test_menu_binding(self):
        c = self.c
        self.assertEqual(c.p.edits[5].text(), "Alt+M")
        self.assertIn(10, c.keys.active.values())
        c.auto = True
        c.items = [(QRect(5, 5, 100, 30), "تجربة")]
        before = (c.generation, c.items, c.auto)
        c.action(10)
        self.assertTrue(c.p.isVisible())
        c.action(10)
        self.assertFalse(c.p.isVisible())
        self.assertEqual(before, (c.generation, c.items, c.auto))
        clear = next(
            b
            for b in c.p.findChildren(QPushButton)
            if b.text() == "✕" and c.p.names[5] in b.accessibleName()
        )
        clear.click()
        self.assertNotIn(10, c.keys.active.values())
        self.assertTrue(Panel().edits[5].text() == "")
        for seq in ("Ctrl+Alt+M", "Alt+M"):
            c.p.edits[5].setText(seq)
            c.action(8)
            self.assertEqual(Panel().edits[5].text(), seq)
            self.assertIn(10, c.keys.active.values())

    def test_fuzzy_boundary_and_three_empty_reads(self):
        c = self.c
        c.auto = True
        c.displayed = "abcdefghijklmnopqrstuvwxy"
        c.items = [(QRect(0, 0, 80, 32), "اختبار")]
        current = "abcdefghijklmnopqrstuv123"
        self.assertTrue(similar(c.displayed, current))
        self.assertFalse(similar(c.displayed, "abcdefghijklmnopqrstu1234"))
        with (
            patch.object(c.overlay, "hide") as hide,
            patch.object(c, "refresh") as redraw,
            patch("translate.translate") as translate,
            patch.object(c.vision, "read", return_value=[(0, 0, 80, 32, current)]),
        ):
            c.complete(c.generation, [], "")
            c.complete(c.generation, [], "")
            c.process(
                c.generation, None, 1, False, True, 0, "", QPoint(), c.displayed, None
            )
            self.assertEqual(c.empty_count, 0)
            translate.assert_not_called()
            redraw.assert_not_called()
            for _ in range(2):
                c.complete(c.generation, [], "")
            hide.assert_not_called()
            c.complete(c.generation, [], "")
            hide.assert_called_once()
            self.assertIsNone(c.items)

    def test_debounce_before_translation(self):
        c = self.c
        c.auto = True
        frames = [np.full((50, 120), n, np.uint8) for n in (0, 80, 160, 160)]
        lines = [[(0, 0, 110, 24, s)] for s in ("Wel", "Welcom", "Welcome")]
        with (
            patch.object(c.vision, "read", side_effect=lines),
            patch("vision.capture", side_effect=frames[1:]),
            patch("main.time.sleep") as delay,
            patch("translate.translate", return_value=(["مرحبًا"], False)) as translate,
            patch.object(c, "refresh"),
        ):
            c.process(
                c.generation,
                frames[0],
                1,
                False,
                True,
                0,
                "",
                QPoint(),
                None,
                (0, 0, 120, 50),
            )
            self.assertEqual(delay.call_args_list, [call(0.25)] * 3)
            translate.assert_called_once()
            self.assertEqual(translate.call_args.args[2], ["Welcome"])

    def test_native_preprocessing(self):
        image = np.zeros((80, 180), np.uint8)
        image[:, 90:] = 220
        image[:, :90] = 160
        with patch("vision.windows_ocr", return_value=[]) as native:
            Vision().read(image, True, True)
            sent = native.call_args.args[0]
            self.assertEqual(sent.shape, (120, 270))
            self.assertGreater(int(sent.max()) - int(sent.min()), 60)


if __name__ == "__main__":
    unittest.main()
