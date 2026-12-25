import ctypes
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QTabWidget, QPushButton

from hotkeys import (
    ChordRecorder,
    DUPLICATE,
    Hotkeys,
    VOICE_REPLY,
    parse_chord,
    format_chord,
)
from main import Controller
from panel import Panel


class HotkeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.held = set()
        state = patch.object(
            ctypes.windll.user32,
            "GetAsyncKeyState",
            side_effect=lambda vk: 0x8000 if vk in self.held else 1,
        )
        state.start()
        self.addCleanup(state.stop)
        self.calls = []
        self.monitor = Hotkeys(self.calls.append)
        self.addCleanup(self.monitor.close)

    def key(self, edit, vk, down=True, repeat=False):
        kind = QEvent.KeyPress if down else QEvent.KeyRelease
        event = QKeyEvent(kind, 0, Qt.NoModifier, 0, vk, 0, "ل", repeat)
        self.app.sendEvent(edit, event)

    def test_english_vk_and_live_recording(self):
        edit = ChordRecorder("")
        self.key(edit, 0x47)
        self.assertEqual(edit.text(), "G")
        self.key(edit, 0x47, False)
        committed = []
        edit.editingFinished.connect(lambda: committed.append(edit.text()))
        self.key(edit, 0x4E)
        self.assertEqual(edit.text(), "N")
        self.key(edit, 0x47)
        self.key(edit, 0x47, repeat=True)
        self.assertEqual(edit.pressed_vks, {78, 71})
        self.assertEqual(edit.active_chord, [78, 71])
        self.assertEqual(edit.text(), "N+G")
        self.key(edit, 78, False)
        self.assertEqual(committed, [])
        self.assertEqual(edit.text(), "N+G")
        self.key(edit, 71, False)
        self.assertEqual(committed, ["N+G"])
        self.assertEqual(edit.text(), "N+G")
        self.assertFalse(edit.pressed_vks)
        self.key(edit, 0xA2)
        self.key(edit, 0x6B)
        self.assertEqual(edit.text(), "Ctrl+Num+")

    def test_all_digits_and_operators(self):
        for i in range(10):
            top = 0x30 + i
            pad = 0x60 + i
            self.assertEqual(format_chord([top]), str(i))
            self.assertEqual(format_chord([pad]), f"Num{i}")
            self.monitor.configure([str(i), f"Num{i}", "", "", "", "", ""])
            self.calls.clear()
            for vk in (top, pad):
                self.held.add(vk)
                self.monitor.poll()
                self.monitor.poll()
                self.held.clear()
                self.monitor.poll()
            self.assertEqual(self.calls, [0, 1])
        for vk, label in {
            106: "Num*",
            107: "Num+",
            108: "NumSeparator",
            109: "Num-",
            110: "Num.",
            111: "Num/",
        }.items():
            self.assertEqual(parse_chord(label), (vk,))
            self.assertEqual(format_chord((vk,)), label)
        self.assertEqual(parse_chord("Ctrl+Num+"), (17, 107))
        self.assertEqual(parse_chord("Num++G"), (107, 71))
        self.monitor.configure(
            ["Num+", "Ctrl+Num+", "F8", "Insert", "A+B+C", "Alt+M", ""]
        )
        self.calls.clear()
        self.held.update([0xBB, 0x31])
        self.monitor.poll()
        self.assertFalse(self.calls)
        self.held.add(107)
        self.monitor.poll()
        self.assertEqual(self.calls[-1], 0)

    def test_rising_release_and_pause(self):
        self.monitor.configure(["N+G", "A+B+C", "", "", "", "", ""])
        self.assertEqual(self.monitor.timer.interval(), 20)
        self.held.add(78)
        self.monitor.poll()
        self.assertEqual(self.calls, [])
        self.held.add(71)
        for _ in range(5):
            self.monitor.poll()
        self.assertEqual(self.calls, [0])
        self.held.remove(78)
        self.monitor.poll()
        self.held.add(78)
        self.monitor.poll()
        self.assertEqual(self.calls, [0, 0])
        self.held = {65, 66}
        self.monitor.poll()
        edit = ChordRecorder("")
        with patch.object(QApplication, "focusWidget", return_value=edit):
            self.held.add(67)
            self.monitor.poll()
        self.monitor.poll()
        self.assertEqual(self.calls, [0, 0])
        self.held.remove(66)
        self.monitor.poll()
        self.held.add(66)
        self.monitor.poll()
        self.assertEqual(self.calls, [0, 0, 1])

    def test_only_internal_duplicates_and_invalid_tokens(self):
        bindings = ["N+G", "G", "Ctrl+Num+", "Num+", "Num1", "1", ""]
        self.monitor.configure(bindings)
        second = Hotkeys(self.calls.append)
        self.addCleanup(second.close)
        second.configure(bindings)
        before = dict(self.monitor.active)
        with self.assertRaisesRegex(ValueError, DUPLICATE):
            self.monitor.configure(["N+G", "G+N", "", "", "", "", ""])
        self.assertEqual(self.monitor.active, before)
        for invalid in ("N++G", "G+", "Unknown", "ل", "Num+G", "+N", "  "):
            with self.assertRaises(ValueError):
                parse_chord(invalid)
        self.monitor.configure([""] * 7)
        self.assertFalse(self.monitor.timer.isActive())

    def test_existing_voice_default_conflict(self):
        with TemporaryDirectory() as tmp:
            store = QSettings(str(Path(tmp) / "existing.ini"), QSettings.IniFormat)
            store.setValue("k1", "Alt+V")
            with patch("startup.settings", return_value=store):
                panel = Panel()
                self.monitor.configure([edit.text() for edit in panel.edits])
                self.assertEqual(panel.edits[1].text(), "Alt+V")
                self.assertEqual(panel.edits[6].text(), "")
                self.assertNotIn(VOICE_REPLY, self.monitor.active.values())

    def test_global_voice(self):
        with (
            TemporaryDirectory() as tmp,
            patch(
                "startup.settings",
                side_effect=lambda: QSettings(
                    str(Path(tmp) / "voice.ini"), QSettings.IniFormat
                ),
            ),
            patch("chat_window.Recorder") as recorder,
            patch("chat_window.cue") as cue,
            patch.object(QApplication, "clipboard") as clipboard,
        ):
            c = Controller(self.app, autostart=True)
            self.addCleanup(c.keys.close)
            self.addCleanup(c.tray.hide)
            c.p.engine.setCurrentIndex(3)
            c.p.key.setText("dummy")
            edit = c.p.edits[6]
            self.assertEqual(edit.text(), "Alt+V")
            edit.setText("M+Alt")
            c.action(8)
            self.assertEqual(c.p.shortcut_error.text(), DUPLICATE)
            edit.setText("N+G")
            c.action(8)
            self.assertEqual(Panel().edits[6].text(), "N+G")
            self.assertEqual(c.keys.active[frozenset((78, 71))], VOICE_REPLY)

            def press():
                self.held.update((78, 71))
                c.keys.poll()
                c.keys.poll()
                self.held.clear()
                c.keys.poll()

            recorder.return_value.stop.return_value = b"mock WAV"
            with (
                patch("chat_window.threading.Thread") as thread,
                patch(
                    "gaming_chat.quick_reply",
                    return_value=dict(reply_en="Go B", understood_ar="روحوا بي"),
                ) as reply,
            ):
                for automatic in (False, True):
                    press()
                    w = c.chat
                    self.assertFalse(w.isVisible())
                    self.assertIs(w.audio, recorder.return_value)
                    self.assertTrue(
                        w.voice_limit.isActive() and w.voice_limit.isSingleShot()
                    )
                    self.assertEqual(w.voice_limit.interval(), 20000)
                    if automatic:
                        w.voice_limit.timeout.emit()
                    else:
                        press()
                    self.assertIsNone(w.audio)
                    self.assertFalse(w.voice_limit.isActive() or w.pulse.isActive())
                    self.assertTrue(w.reply_busy)
                    press()
                    self.assertIsNone(w.audio)
                    worker = thread.call_args.kwargs
                    worker["target"](*worker["args"])
                    self.assertEqual(reply.call_args.args[-1], b"mock WAV")
                    self.assertFalse(w.reply_busy)
                    self.assertEqual(w.english.text(), "Go B")
                    clipboard.return_value.setText.assert_called_with("Go B")
                    w.close()
            self.assertEqual(
                cue.call_args_list,
                [call((880, 60)), call((520, 60)), call((1046, 50), (1318, 70))] * 2,
            )
            clear = next(
                b
                for b in c.p.findChildren(QPushButton)
                if b.text() == "✕" and c.p.names[6] in b.accessibleName()
            )
            clear.click()
            self.assertNotIn(VOICE_REPLY, c.keys.active.values())
            self.assertEqual(Panel().edits[6].text(), "")
            press()
            self.assertEqual(recorder.return_value.start.call_count, 2)

    def test_save_reload_and_duplicate_message(self):
        with (
            TemporaryDirectory() as tmp,
            patch(
                "startup.settings",
                side_effect=lambda: QSettings(
                    str(Path(tmp) / "test.ini"), QSettings.IniFormat
                ),
            ),
        ):
            c = Controller(self.app)
            try:
                tabs = c.p.findChild(QTabWidget)
                tabs.setCurrentIndex(3)
                first, second = c.p.edits[:2]
                for vk in (78, 71):
                    self.key(first, vk)
                for vk in (71, 78):
                    self.key(first, vk, False)
                c.action(8)
                self.assertEqual(Panel().edits[0].text(), "N+G")
                second.setText("G+N")
                c.action(8)
                self.assertEqual(c.p.shortcut_error.text(), DUPLICATE)
                self.assertFalse(c.p.shortcut_error.isHidden())
                self.assertEqual(Panel().edits[1].text(), "Alt+T")
                second.setText("Ctrl+Num+")
                c.action(8)
                self.assertTrue(c.p.shortcut_error.isHidden())
                self.assertEqual(Panel().edits[1].text(), "Ctrl+Num+")
            finally:
                c.keys.close()
                c.tray.hide()
                c.p.hide()


if __name__ == "__main__":
    unittest.main()
