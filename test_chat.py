"""Offline game chat tests. Use synthetic images, mock network, mic and clipboard."""

import base64
import ctypes
import io
import json
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt, QPoint, QRect, QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
import winmm_recorder as winmm

import gaming_chat as chat
from chat_window import ChatWindow, MessageCard
from desktop import Monitor, anchor, monitors
from overlay import Snip, DesktopOverlay
from panel import Panel
from vision import capture

MSG = dict(
    player="Ace",
    original_en="nt team",
    arabic="محاولة حلوة يا فريق",
    slang_notes=["nt = محاولة حلوة"],
)
REPLY = {"understood_ar": "ممكن ترمي لي سلاح؟", "reply_en": "Can you drop me a gun"}


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_virtual_desktop(self):
        left = Monitor("left", QRect(-2400, -200, 2400, 1350), 1.5)
        top = Monitor("upper", QRect(269, -1080, 1920, 1080), 1.25)
        primary = Monitor("primary", QRect(0, 0, 1920, 1080), 1)
        self.assertEqual(left.point(QPoint(100, 80)), QPoint(-2250, -80))
        self.assertEqual(top.point(QPoint(100, 80)), QPoint(394, -980))
        self.assertEqual(
            left.local(QRect(-2250, -80, 300, 60)), QRect(100, 80, 200, 40)
        )
        self.assertEqual(
            left.physical(QRect(100, 80, 200, 40)), QRect(-2250, -80, 300, 60)
        )
        self.assertEqual(
            top.physical(QRect(100, 80, 200, 40)), QRect(394, -980, 250, 50)
        )
        self.assertEqual(
            primary.physical(QRect(100, 80, 200, 40)), QRect(100, 80, 200, 40)
        )
        seam = QRect(-120, 100, 600, 60)
        self.assertEqual(anchor(seam, [left, top, primary]), primary)
        self.assertEqual(
            left.local(seam.intersected(left.pixels)), QRect(1520, 200, 80, 40)
        )

    def test_real_screens_selection_and_capture(self):
        displays = monitors()
        other = next(
            (m for m in displays if m.screen != self.app.primaryScreen()), displays[0]
        )
        snip = Snip(self.app.primaryScreen())
        self.assertEqual(len(snip.windows), len(displays))
        chosen = []
        snip.selected.connect(chosen.append)
        target = next(w for w in snip.windows if w.monitor.screen == other.screen)
        QTest.mousePress(target, Qt.LeftButton, pos=QPoint(80, 100))
        QTest.mouseRelease(target, Qt.LeftButton, pos=QPoint(439, 249))
        rect = chosen[0]
        self.assertEqual(rect.topLeft(), other.point(QPoint(80, 100)))
        fixture = QLabel("Chat", None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        fixture.setScreen(other.screen)
        fixture.setStyleSheet("background:white;color:black")
        fixture.setGeometry(
            QRect(60, 80, 420, 200).translated(other.screen.geometry().topLeft())
        )
        fixture.show()
        self.addCleanup(fixture.hide)
        QTest.qWait(250)
        gray = capture(rect.getRect())
        self.assertGreater(gray.mean(), 230)
        overlay = DesktopOverlay()
        self.addCleanup(overlay.hide)
        boxes = [
            (QRect(d.point(QPoint(80, 100)), rect.size()), "اختبار") for d in displays
        ]
        overlay.display(displays, boxes, 22, 88)
        QTest.qWait(150)
        self.assertEqual(len(overlay.windows), len(displays))
        self.assertTrue(overlay.excluded)
        self.assertEqual(
            [w.geometry() for w in overlay.windows],
            [m.screen.geometry() for m in displays],
        )
        self.assertLess(np.abs(capture(rect.getRect()).astype(float) - gray).mean(), 1)


class ChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = QSettings(str(Path(tmp.name) / "chat.ini"), QSettings.IniFormat)
        with patch("startup.settings", return_value=store):
            panel = Panel()
        panel.engine.setCurrentIndex(3)
        panel.key.setText("dummy")
        window = ChatWindow(panel)
        self.addCleanup(window.close)
        return window

    def test_incremental_lines(self):
        initial = [
            "[12:20] Ace: nt team",
            "Sam: rotate to B please",
            "System: round started",
            "HUD: FPS 90",
        ]
        fresh, seen = chat.fresh_lines(initial, [])
        self.assertEqual(
            fresh,
            [
                ("Ace", "nt team"),
                ("Sam", "rotate to B please"),
            ],
        )
        fresh, seen = chat.fresh_lines(
            ["Sam: rotate to B p1ease", "Ace: eco", "Ace: eco", "Sam: eco"], seen
        )
        self.assertEqual(fresh, [("Ace", "eco")])
        self.assertFalse(chat.fresh_lines(initial, seen)[0])
        self.assertEqual(
            chat.fresh_lines(["LongNickname: A", "LongNickname: B"], [])[0],
            [("LongNickname", "A"), ("LongNickname", "B")],
        )

    def test_mixed_frame_and_poll_recovery(self):
        w = self.window()
        w.selected(QRect(0, 0, 300, 100))
        english = "ok lets go B and flank him"
        bodies = ["rotate to mid", "hold the site", english, english]
        frames = [
            [
                (0, 0, 240, 20, "النظام: Wolf انضم"),
                (0, 25, 240, 20, "Ace: هيا بنا"),
                (0, 50, 240, 20, "3asm: " + body),
            ]
            for body in bodies
        ]
        translated = dict(
            MSG, player="3asm", original_en=english, arabic="يلا نروح B ونلتف عليه"
        )
        with (
            patch("chat_window.threading.Thread") as worker,
            patch(
                "vision.capture",
                side_effect=[
                    np.full((100, 300), v, np.uint8) for v in (0, 70, 140, 140)
                ],
            ),
            patch("vision.Vision.read", side_effect=frames),
            patch(
                "gaming_chat.generate",
                side_effect=[
                    "[]",
                    '{"messages":[]}',
                    RuntimeError("temporary"),
                    [translated],
                ],
            ) as gen,
        ):
            w.follow.click()
            for index in range(4):
                if index:
                    w.timer.timeout.emit()
                self.assertEqual(worker.call_count, index + 1)
                w.read_lines(*worker.call_args.kwargs["args"])
                payload = json.loads(gen.call_args.args[3][0]["text"])
                self.assertEqual(
                    payload["new_lines"], [dict(player="3asm", message=bodies[index])]
                )
                self.assertTrue(w.follow.isChecked() and w.timer.isActive())
                self.assertFalse(w.busy)
                if index < 2:
                    self.assertEqual(w.status.text(), "متابعة الشات مفعّلة")
                    self.assertEqual(w.messages, [])
                    self.assertEqual(len(w.history), index + 1)
                if index == 2:
                    self.assertIn("temporary", w.status.text())
            self.assertEqual(w.messages, [translated])
            self.assertEqual(gen.call_count, 4)

    def test_notifications_skip_locally(self):
        lines = [
            "System: ready",
            "(النظام) Wolf: ready",
            "[System] Wolf: ready",
            "Systern: ready",
            "النطام: ready",
            "ready :النظام",
            "go now",
            "Ace: مرحبا",
        ]
        lines.extend(
            "Wolf: " + event
            for event in (
                "أصبح قائد Team",
                "قبل دعوتك Ace",
                "Ace انضم",
                "Ace غادر",
                "party leader",
                "joined",
                "left",
                "accepted your invite",
            )
        )
        with patch("gaming_chat.generate") as gen:
            self.assertEqual(chat.translate_lines(3, "dummy", lines), [])
            gen.assert_not_called()

    def test_partial_fenced_batch(self):
        rows = [None, {}, dict(MSG, arabic=""), dict(MSG, arabic="nt team"), MSG]
        for obj in (rows, {"messages": rows}):
            raw = "```json\n" + json.dumps(obj) + "\n```"
            with patch("gaming_chat.generate", return_value=raw):
                self.assertEqual(
                    chat.translate_lines(3, "dummy", ["Wolf: hello", "Ace: nt team"]),
                    [MSG],
                )

    def test_ocr_feed_to_reply(self):
        w = self.window()
        w.show()
        first = [
            (0, 5, 90, 24, "Ace: nt team"),
            (0, 35, 100, 24, "System: match point"),
        ]
        second = [(0, 5, 90, 24, "Ace: nt team!"), (0, 35, 120, 24, "Wolf: rotate now")]
        frames = [np.full((100, 200), value, np.uint8) for value in (0, 100, 200)]
        with (
            patch("vision.capture", side_effect=frames),
            patch("vision.Vision.read", side_effect=[first, second, second]),
            patch(
                "gaming_chat.translate_lines",
                side_effect=[
                    [MSG],
                    [dict(MSG, player="Wolf", original_en="rotate now")],
                ],
            ) as translate,
        ):
            for _ in frames:
                w.read_lines(
                    w.version, (0, 0, 200, 100), w.credentials(), w.frame, w.history
                )
            self.assertEqual(
                [args.args[-1] for args in translate.call_args_list],
                [
                    [("Ace", "nt team")],
                    [("Wolf", "rotate now")],
                ],
            )
            self.assertEqual(len(w.messages), 2)
        with (
            patch(
                "gaming_chat.quick_reply", return_value=chat.parse_reply(REPLY)
            ) as reply,
            patch.object(QApplication, "clipboard") as clipboard,
        ):
            w.input.setText("ممكن ترمي لي سلاح؟")
            w.input.returnPressed.emit()
            for _ in range(100):
                if not w.reply_busy:
                    break
                QTest.qWait(15)
            self.assertFalse(w.reply_busy)
            self.assertEqual(reply.call_args.args[2], w.messages)
            clipboard.return_value.setText.assert_called_once_with(
                "Can you drop me a gun?"
            )

    def test_incoming_json(self):
        rows = [
            dict(MSG, player="(Ace)"),
            dict(MSG, player="System"),
            dict(MSG, player="", original_en="Buy phase", is_chat=False),
            {},
            None,
        ]
        result = chat.parse_messages(json.dumps({"messages": rows}))
        self.assertEqual([m["player"] for m in result], ["Ace", "System", ""])
        card = MessageCard(result[-1])
        backup = MessageCard(dict(MSG, fallback=True))
        self.assertEqual(backup.findChild(QLabel, "fallback").text(), "ترجمة احتياطية")
        self.assertIsNone(card.findChild(QLabel, "author"))
        self.assertEqual(card.findChild(QLabel, "source").text(), "Buy phase")
        self.assertEqual(card.findChild(QLabel, "translation").text(), MSG["arabic"])
        self.assertEqual(
            chat.fresh_lines(["", "|", "A", "Go", "100 FPS", "Round 2"], [])[0],
            [],
        )
        self.assertEqual(chat.parse_messages({"messages": []}), [])
        with self.assertRaises(ValueError):
            chat.parse_messages({"error": "no messages"})
        with patch(
            "gaming_chat.generate", return_value=json.dumps({"messages": [MSG]})
        ) as gen:
            self.assertEqual(chat.translate_lines(3, "dummy", ["Ace: nt team"]), [MSG])
            self.assertIn("Valorant", gen.call_args.args[2])

    def test_reply_and_context(self):
        context = [dict(MSG, player=str(i)) for i in range(8)]
        with patch("gaming_chat.generate", return_value=json.dumps(REPLY)) as gen:
            reply = chat.quick_reply(1, "dummy", context, "ممكن ترمي لي سلاح؟")
            self.assertEqual(reply["reply_en"], "Can you drop me a gun?")
            data = json.loads(gen.call_args.args[3][0]["text"])
            self.assertEqual(data["recent_chat"], context[-5:])
            self.assertEqual(data["reply_ar"], "ممكن ترمي لي سلاح؟")
        self.assertEqual(
            chat.parse_reply(dict(REPLY, understood_ar="سؤال"), "وينهم؟")["reply_en"][
                -1
            ],
            "?",
        )
        with self.assertRaises(ValueError):
            chat.parse_reply({"reply_en": "", "understood_ar": ""})

    def test_mono_wav_and_inline_audio(self):
        pcm = np.full((48000, 2), 0.25, dtype="<f4").tobytes()
        data = chat.wav_bytes(pcm, 48000, 2, "Float")
        with wave.open(io.BytesIO(data), "rb") as wav:
            self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 16000))
        with patch("gaming_chat.requests.post") as post:
            post.return_value.json.return_value = {
                "candidates": [{"content": {"parts": [{"text": json.dumps(REPLY)}]}}]
            }
            reply = chat.quick_reply(3, "dummy", [], audio=data)
            self.assertTrue(reply["reply_en"].endswith("?"))
            self.assertIn("gemini-3.5-flash-lite", post.call_args.args[0])
            inline = post.call_args.kwargs["json"]["contents"][0]["parts"][1][
                "inline_data"
            ]
            self.assertEqual(inline["mime_type"], "audio/wav")
            self.assertEqual(base64.b64decode(inline["data"]), data)

    def test_clipboard_only_and_cancellation(self):
        w = self.window()
        w.input.setText("سلاح؟")
        with patch.object(QApplication, "clipboard") as clipboard:
            w.on_reply(w.reply_version, (chat.parse_reply(REPLY), "سلاح؟"), "")
            clipboard.return_value.setText.assert_called_once_with(
                "Can you drop me a gun?"
            )
            self.assertEqual(w.badge.text(), "تم النسخ تلقائياً ✓")
            self.assertEqual(w.input.text(), "")
            w.copy.click()
            self.assertEqual(clipboard.return_value.setText.call_count, 2)
            old = w.reply_version
            w.close()
            w.on_reply(old, (chat.parse_reply(REPLY), ""), "")
            self.assertEqual(clipboard.return_value.setText.call_count, 2)

    def test_feed_and_geometry(self):
        w = self.window()
        w.resize(445, 505)
        w.show()
        w.pin.click()
        w.on_lines(
            w.version, (None, [], [dict(MSG, player=str(i)) for i in range(12)]), ""
        )
        QTest.qWait(400)
        bar = w.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.maximum(), bar.value())
        w.reset_feed()
        self.assertFalse(w.messages)
        w.close()
        again = ChatWindow(w.panel)
        self.addCleanup(again.close)
        self.assertTrue(again.pin.isChecked())
        self.assertEqual(again.size(), w.size())

    def test_record_indicator_and_stop(self):
        w = self.window()
        with (
            patch("chat_window.cue"),
            patch("chat_window.Recorder") as recorder,
            patch.object(w, "start_reply") as send,
        ):
            data = winmm.encode_wav(bytes(32000))
            recorder.return_value.stop.return_value = data
            w.mic.click()
            self.assertTrue(w.pulse.isActive())
            self.assertIn("0:00", w.feedback.text())
            self.assertEqual(w.mic.text(), "■")
            w.mic.click()
            self.assertFalse(w.pulse.isActive())
            send.assert_called_once_with("", data)

    def test_player_colors(self):
        for rgb, expected in [
            ((255, 0, 0), "#FF5A65"),
            ((255, 0, 60), "#FF5A65"),
            ((0, 255, 255), "#4DA6FF"),
            ((0, 0, 255), "#4DA6FF"),
            ((180, 0, 255), "#C084FC"),
            ((255, 220, 0), "#FACC15"),
            ((0, 255, 0), "#4ADE80"),
            ((255, 255, 255), "#4DA6FF"),
            ((55, 0, 0), "#4DA6FF"),
        ]:
            pixels = np.full((30, 60, 3), 255, np.uint8)
            pixels[0:5] = (30, 10, 20)
            pixels[10:15, 10:15] = rgb
            self.assertEqual(chat.player_color(pixels), expected)

    def test_white_name_with_subpixel_edges(self):
        fringe = np.array(
            [[219, 149, 87], [255, 255, 255], [87, 149, 219]], dtype=np.uint8
        )
        frame = np.tile(fringe, (10, 10, 1))
        colors = {}
        chat.chat_rows(
            [(0, 0, 30, 10, "Ace:"), (30, 0, 35, 10, "hello")], frame, colors
        )
        self.assertEqual(list(colors.values()), [chat.TEAM_BLUE])

    def test_name_crop_and_card(self):
        w = self.window()
        frame = np.full((60, 150, 3), (0, 255, 0), np.uint8)
        frame[:20, 0:30] = (255, 0, 0)
        frame[30:50, 90:120] = (255, 0, 255)
        boxes = [
            (0, 0, 30, 20, "Ace:"),
            (35, 0, 90, 20, "nt team"),
            (0, 30, 80, 20, "rotate :"),
            (90, 30, 30, 20, "Fox"),
            (120, 30, 30, 20, "(All)"),
        ]
        with (
            patch("vision.capture", return_value=frame),
            patch("vision.Vision.read", return_value=boxes),
            patch(
                "gaming_chat.translate_lines",
                return_value=[
                    dict(MSG),
                    dict(MSG, player="Fox", original_en="rotate", fallback=True),
                ],
            ),
        ):
            w.read_lines(w.version, (0, 0, 150, 60), w.credentials(), None, [])
        self.assertEqual(
            [item["player_color"] for item in w.messages], ["#FF5A65", "#C084FC"]
        )
        card = w.feed.itemAt(1).widget()
        self.assertIn("border", card.styleSheet())
        card.ensurePolished()
        for name, color in (("author", "#ff5a65"), ("translation", "#ffffff")):
            field = card.findChild(QLabel, name)
            field.ensurePolished()
            self.assertEqual(
                field.palette().color(field.foregroundRole()).name(), color
            )

    def test_preferred_stereo_pcm_formats(self):
        for fmt, dtype, amplitude in [("Int16", "<i2", 8192), ("Float", "<f4", 0.25)]:
            with self.subTest(fmt=fmt):
                signal = np.zeros((48000, 2), dtype=dtype)
                signal[:, 0] = amplitude
                data = chat.wav_bytes(signal.tobytes(), 48000, 2, fmt)
                with wave.open(io.BytesIO(data), "rb") as wav:
                    self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 16000))
                    pcm = np.frombuffer(wav.readframes(16000), dtype="<i2")
                    self.assertTrue(np.allclose(pcm, 4096, atol=1))

    def test_mic_error_and_permissions(self):
        w = self.window()
        with patch("chat_window.Recorder") as recorder, patch("os.startfile") as launch:
            error = winmm.WinMMError(winmm.native_api(), "waveInOpen", 2)
            recorder.return_value.start.side_effect = error
            w.mic.click()
            self.assertIn(str(error), w.feedback.text())
            self.assertFalse(w.permissions.isHidden())
            self.assertFalse(w.pulse.isActive())
            launch.assert_not_called()
            w.permissions.click()
            launch.assert_called_once_with("ms-settings:privacy-microphone")

    def test_assistant_screenshot_affinity(self):
        w = self.window()
        w.show()
        for pinned in (False, True):
            w.pin.setChecked(pinned)
            QTest.qWait(60)
            affinity = ctypes.c_ulong(99)
            self.assertTrue(
                ctypes.windll.user32.GetWindowDisplayAffinity(
                    ctypes.c_void_p(int(w.winId())), ctypes.byref(affinity)
                )
            )
            self.assertEqual(affinity.value, 0)

    def test_first_capture_and_live_status(self):
        w = self.window()
        w.selected(QRect(-900, 120, 300, 100))
        progress = []
        w.progress.connect(lambda token, message: progress.append(message))
        with patch("chat_window.threading.Thread") as worker:
            w.follow.click()
            worker.return_value.start.assert_called_once()
            self.assertIn("جارٍ قراءة", w.status.text())
            args = worker.call_args.kwargs["args"]
            self.assertEqual(args[1], (-900, 120, 300, 100))
            self.assertIsNone(args[3])
        with (
            patch("vision.capture", return_value=np.zeros((100, 300), np.uint8)),
            patch("vision.Vision.read", return_value=[]),
        ):
            w.read_lines(*args)
            self.assertEqual(w.status.text(), "لا يوجد نص إنجليزي في المنطقة المحددة")
        with (
            patch("vision.capture", return_value=np.zeros((100, 300), np.uint8)),
            patch("vision.Vision.read", return_value=[(0, 0, 20, 20, "Ace: Go now")]),
            patch(
                "gaming_chat.translate_lines",
                side_effect=RuntimeError("Model unavailable"),
            ),
        ):
            w.read_lines(*args)
            self.assertIn("تمت قراءة النص وجارٍ الترجمة...", progress)
            self.assertIn("Model unavailable", w.status.text())
            self.assertTrue(w.follow.isChecked())
            self.assertTrue(w.timer.isActive())
            self.assertFalse(w.busy)
        with patch("vision.capture", side_effect=RuntimeError("Capture failed")):
            w.read_lines(w.version, args[1], w.credentials(), None, [])
            self.assertIn("Capture failed", w.status.text())
