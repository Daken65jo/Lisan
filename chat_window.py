"""Independent RTL game chat window. The clipboard is the only game-facing output."""

import math
import threading
import time
import winsound

from PySide6.QtCore import (
    Qt,
    QTimer,
    Signal,
    QPropertyAnimation,
    QEasingCurve,
    QSignalBlocker,
)
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QWidget,
    QLineEdit,
    QSizePolicy,
)
from winmm_recorder import Recorder, open_microphone_settings

from overlay import Snip
from panel import STYLE
from resources import app_icon
import gemini
import gaming_chat as chat


def cue(*tones):
    def play():
        try:
            for frequency, duration in tones:
                winsound.Beep(frequency, duration)
        except (RuntimeError, OSError):
            pass  # A missing audio output must not interrupt the reply.

    threading.Thread(target=play, daemon=True).start()


CHAT_STYLE = (
    STYLE
    + """
QPushButton {padding:6px 9px;font-size:10pt;}
QPushButton:checked {background:#163e3d;color:#84f2da;border-color:#48bda5;}
QPushButton:disabled {color:#768297;}
QFrame#card {background:#1b2333;border:1px solid #303d54;border-radius:12px;}
QFrame#card QLabel, QFrame#preview QLabel {background:transparent;}
QLabel#author {font:bold 11pt 'Segoe UI'; color:#82ebd6;}
QLabel#source {font:10pt 'Segoe UI';color:#abbcd4;}
QLabel#translation {font:600 14pt 'Segoe UI'; color:#FFFFFF;}
QFrame#card QLabel#chip {background:#2b3951; color:#c6defe; font-size:10pt; border-radius:6px;padding:3px 6px;}
QFrame#preview {background:#162e32;border:1px solid #285451;border-radius:9px;}
QLabel#copied {font-size:10pt;color:#87efcc;}
QScrollArea {border:0;}
QScrollBar:vertical {width:7px;background:#121927;}
QScrollBar::handle:vertical {min-height:22px;border-radius:3px;background:#415470;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QPushButton#mic {font:15pt 'Segoe UI Emoji';padding:3px 8px;}
"""
)


def label(text, name, direction=Qt.RightToLeft):
    item = QLabel(objectName=name)
    item.setTextFormat(Qt.PlainText)
    item.setText(text)
    item.setWordWrap(True)
    item.setLayoutDirection(direction)
    item.setAlignment(
        Qt.AlignAbsolute
        | Qt.AlignVCenter
        | (Qt.AlignRight if direction == Qt.RightToLeft else Qt.AlignLeft)
    )
    item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return item


class MessageCard(QFrame):
    def __init__(self, message):
        super().__init__(objectName="card")
        col = QVBoxLayout(self)
        col.setContentsMargins(13, 10, 13, 12)
        col.setSpacing(5)
        if message.get("player"):
            color = message.get("player_color", chat.TEAM_BLUE)
            author = label("(" + message["player"] + ")", "author", Qt.LeftToRight)
            author.setStyleSheet(f"color:{color};")
            col.addWidget(author)
            if color == chat.ENEMY_RED:
                self.setStyleSheet(
                    "QFrame#card {border:1px solid rgba(255,90,101,110);}"
                )
        if message.get("fallback"):
            badge = label("ترجمة احتياطية", "fallback")
            badge.setStyleSheet("color:#f2c779;font-size:9pt;")
            col.addWidget(badge)
        col.addWidget(label(message["original_en"], "source", Qt.LeftToRight))
        col.addWidget(label(message["arabic"], "translation"))
        if message["slang_notes"]:
            grid = QGridLayout()
            grid.setSpacing(5)
            for i, note in enumerate(message["slang_notes"]):
                chip = label(note, "chip", Qt.LeftToRight)
                grid.addWidget(chip, i // 2, i % 2)
            col.addLayout(grid)


def failure(stage, exc, key):
    detail = str(exc) or type(exc).__name__
    response = getattr(exc, "response", None)
    if response is not None:
        detail = gemini.connection_error(exc)
        try:
            reason = response.json()["error"]["message"]
            if reason:
                detail += f" — {reason}"
        except (TypeError, ValueError, KeyError):
            pass
    if key:
        detail = detail.replace(key, "[محجوب]")
    return f"{stage} — {detail}"


class ChatWindow(QWidget):
    background_error = Signal(str)
    progress = Signal(int, str)
    received = Signal(int, object, str)
    replied = Signal(int, object, str)

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.settings = panel.settings
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setWindowTitle("مساعد الشات والرد السريع")
        self.setWindowIcon(app_icon())
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet(CHAT_STYLE)
        self.resize(525, 650)
        self.setMinimumSize(365, 345)
        self.snip = self.region = self.vision = self.frame = None
        self.history = []
        self.messages = []
        self.version = self.reply_version = 0
        self.busy = False
        self.audio = None
        self.reply_busy = False
        self.timer = QTimer(self)
        self.timer.setInterval(650)
        self.timer.timeout.connect(self.scan)
        self.received.connect(self.on_lines)
        self.progress.connect(self.show_progress)
        self.replied.connect(self.on_reply)
        self.pulse = QTimer(self)
        self.pulse.setInterval(90)
        self.pulse.timeout.connect(self.tick)
        self.voice_limit = QTimer(self)
        self.voice_limit.setSingleShot(True)
        self.voice_limit.setTimerType(Qt.PreciseTimer)
        self.voice_limit.setInterval(20000)
        self.voice_limit.timeout.connect(self.finish_voice)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(9)
        tools = QGridLayout()
        tools.setSpacing(6)
        self.choose = QPushButton("تحديد مربع الشات")
        self.follow = QPushButton("متابعة الشات", checkable=True)
        self.pin = QPushButton("تثبيت بالأعلى", checkable=True)
        self.clear = QPushButton("مسح السجل")
        for i, button in enumerate((self.choose, self.follow, self.pin, self.clear)):
            tools.addWidget(button, i // 2, i % 2)
        self.choose.clicked.connect(self.select)
        self.follow.toggled.connect(self.watch)
        self.pin.toggled.connect(self.pin_window)
        self.clear.clicked.connect(self.reset_feed)
        outer.addLayout(tools)
        self.status = label("حدّد مربع الشات في اللعبة، ثم فعّل المتابعة.", "hint")
        outer.addWidget(self.status)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        self.feed = QVBoxLayout(body)
        self.feed.setContentsMargins(1, 2, 1, 2)
        self.feed.setSpacing(8)
        self.feed.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(body)
        self.empty = label(
            "ستظهر هنا الأسطر المقروءة وترجمتها وشرح مصطلحات اللعب.", "hint"
        )
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMargin(18)
        self.feed.addWidget(self.empty)
        outer.addWidget(self.scroll, 1)
        bar = self.scroll.verticalScrollBar()
        self.animation = QPropertyAnimation(bar, b"value", self)
        self.animation.setDuration(200)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        bar.rangeChanged.connect(self.scroll_end)

        self.preview = QFrame(objectName="preview")
        layout = QGridLayout(self.preview)
        self.english = label("", "author", Qt.LeftToRight)
        self.english.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.badge = label("تم النسخ تلقائياً ✓", "copied")
        self.copy = QPushButton("نسخ")
        self.copy.clicked.connect(self.copy_reply)
        layout.addWidget(self.english, 0, 0, 1, 2)
        layout.addWidget(self.badge, 1, 0)
        layout.addWidget(self.copy, 1, 1)
        self.preview.hide()
        outer.addWidget(self.preview)
        self.feedback = label(
            "تُرسل كل الأسطر الجديدة والردود الصوتية أو المكتوبة إلى Gemini. الصق الرد بنفسك داخل اللعبة.",
            "hint",
        )
        outer.addWidget(self.feedback)
        self.permissions = QPushButton("فتح أذونات المايك في ويندوز")
        self.permissions.clicked.connect(self.open_permissions)
        self.permissions.hide()
        outer.addWidget(self.permissions)
        composer = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setProperty("chatComposer", True)
        self.input.setPlaceholderText("اكتب ردّك بالعربية…")
        self.input.setLayoutDirection(Qt.RightToLeft)
        self.input.returnPressed.connect(self.send_text)
        self.send = QPushButton("إرسال/ترجمة الرد", objectName="primary")
        self.send.clicked.connect(self.send_text)
        self.mic = QPushButton("🎙️", objectName="mic")
        self.mic.setToolTip(
            "انقر للتسجيل من ميكروفون ويندوز الافتراضي، ثم انقر مجددًا للإيقاف وترجمة الرد."
        )
        self.mic.setAccessibleName("تسجيل رد صوتي")
        self.mic.clicked.connect(self.microphone)
        composer.addWidget(self.input, 1)
        composer.addWidget(self.mic)
        composer.addWidget(self.send)
        outer.addLayout(composer)
        if self.settings.value("chat/top", False, bool):
            self.pin.setChecked(True)
        geometry = self.settings.value("chat/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        panel.engine.currentIndexChanged.connect(self.credentials_changed)
        panel.key.textEdited.connect(self.credentials_changed)

    def pin_window(self, checked):
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        self.settings.setValue("chat/top", checked)
        if visible:
            self.show()

    def scroll_end(self, minimum, maximum):
        self.animation.stop()
        self.animation.setStartValue(self.scroll.verticalScrollBar().value())
        self.animation.setEndValue(maximum)
        self.animation.start()

    def credentials(self):
        engine = self.panel.engine.currentIndex()
        key = self.panel.key.text().strip()
        if engine not in gemini.MODELS or not key:
            return None
        return engine, key

    def credentials_changed(self):
        self.follow.setChecked(False)
        self.cancel_reply()
        self.status.setText("تغيّرت إعدادات المحرّك. فعّل المتابعة لاستئناف الترجمة.")

    def select(self):
        if self.snip:
            return
        self.follow.setChecked(False)
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        self.snip = Snip(screen)
        self.snip.selected.connect(self.selected)

    def selected(self, rect):
        self.snip = None
        if rect:
            self.region = rect
            self.frame = None
            self.history = []
            self.status.setText("تم تحديد مربع الشات. اضغط على «متابعة الشات» للبدء.")

    def watch(self, active):
        self.version += 1
        self.timer.stop()
        self.busy = False
        if not active:
            self.status.setText("المتابعة متوقفة")
            return
        if not self.region or not self.credentials():
            with QSignalBlocker(self.follow):
                self.follow.setChecked(False)
            self.status.setText(
                "حدّد مربع الشات أولًا."
                if not self.region
                else "اختر محرّك Gemini وأدخل المفتاح في تبويب «المحرّك»."
            )
            return
        self.frame = None
        self.status.setText("جارٍ قراءة المنطقة...")
        self.timer.start()
        self.scan()

    def reset_feed(self):
        self.version += 1
        self.busy = False
        self.messages.clear()
        if self.follow.isChecked():
            self.status.setText("المتابعة مفعّلة. بانتظار نص جديد.")
        while self.feed.count() > 1:
            self.feed.takeAt(1).widget().deleteLater()
        self.empty.show()
        self.preview.hide()
        self.english.clear()
        self.cancel_reply()
        self.feedback.setText("مُسح السجل. لن تُعاد الرسائل الظاهرة في مربع الشات.")

    def scan(self):
        if self.busy or not self.follow.isChecked() or not self.credentials():
            return
        self.busy = True
        args = (
            self.version,
            self.region.getRect(),
            self.credentials(),
            self.frame,
            self.history,
        )
        threading.Thread(target=self.read_lines, args=args, daemon=True).start()

    def show_progress(self, token, message):
        if token == self.version:
            self.status.setText(message)

    def read_lines(self, token, rect, credentials, last, history):
        stage = "تعذّر التقاط المنطقة"
        try:
            from vision import Vision, capture, signature, difference

            frame = capture(rect, chat_mode=True)
            rgb = frame if frame.ndim == 3 else None
            gray = rgb.max(axis=2) if rgb is not None else frame
            small = signature(gray)
            if last is not None and difference(last, small) * small.size < 10:
                self.received.emit(token, None, "")
                return
            self.progress.emit(token, "جارٍ قراءة المنطقة...")
            stage = "تعذّر التعرّف على النص"
            if self.vision is None:
                self.vision = Vision()
            colors = {}
            lines = chat.chat_rows(
                self.vision.read(gray, True, True, chat_mode=True), rgb, colors
            )
            fresh, seen = chat.fresh_lines(lines, history)
            if token != self.version:
                return
            translated = []
            if fresh:
                fresh = chat.check_digits(self.vision, gray, fresh)
                if token != self.version:
                    return
                self.progress.emit(token, "تمت قراءة النص وجارٍ الترجمة...")
                stage = "تعذّرت الترجمة عبر Gemini"
                translated = chat.translate_lines(*credentials, fresh)
                for item in translated:
                    key = (
                        chat.normalize(item["player"]),
                        chat.normalize(item["original_en"]),
                    )
                    if key in colors:
                        item["player_color"] = colors[key]
                if not translated:
                    self.progress.emit(token, "متابعة الشات مفعّلة")
            else:
                self.progress.emit(
                    token,
                    "لا يوجد نص إنجليزي في المنطقة المحددة"
                    if not lines
                    else "متابعة الشات مفعّلة",
                )
            self.received.emit(token, (small, seen, translated), "")
        except Exception as exc:
            self.received.emit(token, None, failure(stage, exc, credentials[1]))

    def on_lines(self, token, result, error):
        if token != self.version:
            return
        self.busy = False
        if error:
            self.status.setText(error)
            return
        if result is None:
            return
        self.frame, self.history, messages = result
        if messages:
            self.status.setText(
                f"تمت الترجمة بنجاح. عدد الأسطر الجديدة: {len(messages)}"
            )
        for message in messages:
            self.empty.hide()
            self.messages.append(message)
            self.feed.addWidget(MessageCard(message))
            if len(self.messages) > 200:
                self.messages.pop(0)
                self.feed.takeAt(1).widget().deleteLater()

    def send_text(self):
        text = self.input.text().strip()
        if text and not self.reply_busy and self.audio is None:
            self.start_reply(text, None)

    def start_reply(self, text, recording):
        credentials = self.credentials()
        if not credentials:
            self.feedback.setText("اختر محرّك Gemini وأدخل المفتاح في تبويب «المحرّك».")
            return
        self.reply_busy = True
        self.preview.hide()
        self.controls()
        self.feedback.setText("جارٍ إعداد الرد…")
        context = [
            {k: v for k, v in message.items() if k != "player_color"}
            for message in self.messages[-5:]
        ]
        args = (self.reply_version, credentials, context, text, recording)
        threading.Thread(target=self.reply_worker, args=args, daemon=True).start()

    def reply_worker(self, token, credentials, context, text, recording):
        try:
            reply = chat.quick_reply(*credentials, context, text, recording)
            self.replied.emit(token, (reply, text), "")
        except Exception as exc:
            self.replied.emit(
                token, None, failure("تعذّر إعداد الرد", exc, credentials[1])
            )

    def on_reply(self, token, result, error):
        if token != self.reply_version:
            return
        self.reply_busy = False
        self.controls()
        if error:
            self.reply_error(error)
            return
        reply, typed = result
        if typed and self.input.text().strip() == typed:
            self.input.clear()
        self.english.setText(reply["reply_en"])
        self.feedback.setText(reply["understood_ar"])
        self.preview.show()
        self.copy_reply(True)
        if not typed:
            cue((1046, 50), (1318, 70))

    def copy_reply(self, automatic=False):
        QApplication.clipboard().setText(self.english.text())
        self.badge.setText("تم النسخ تلقائياً ✓" if automatic else "تم النسخ ✓")

    def controls(self):
        self.mic.setEnabled(not self.reply_busy)
        self.send.setEnabled(not self.reply_busy and self.audio is None)
        self.input.setReadOnly(self.audio is not None)

    def open_permissions(self):
        try:
            open_microphone_settings()
        except OSError as exc:
            self.feedback.setText(f"تعذّر فتح إعدادات ويندوز — {exc}")

    def mic_error(self, exc):
        self.permissions.show()
        self.reply_error(f"تعذّر التسجيل — {exc}")

    def reply_error(self, message):
        self.feedback.setText(message)
        if not self.isVisible() or self.isMinimized():
            self.background_error.emit(message)

    def finish_voice(self):
        if self.audio is None:
            return
        try:
            recording = self.stop_audio()
        except Exception as exc:
            self.mic_error(exc)
            return
        self.start_reply("", recording)

    def microphone(self):
        if self.reply_busy:
            return
        self.permissions.hide()
        if self.audio is not None:
            self.finish_voice()
            return
        if not self.credentials():
            self.reply_error("اختر محرّك Gemini وأدخل المفتاح في تبويب «المحرّك».")
            return
        try:
            recorder = Recorder()
            recorder.start()
        except Exception as exc:
            self.mic_error(exc)
            return
        self.audio = recorder
        self.started = time.monotonic()
        self.voice_limit.start()
        cue((880, 60))
        self.mic.setText("■")
        self.mic.setStyleSheet("background:#9e2942;color:white;")
        self.controls()
        self.pulse.start()
        self.tick()

    def tick(self):
        if self.audio is None:
            return
        elapsed = time.monotonic() - self.started
        try:
            self.audio.drain()
            if elapsed >= 2 and not self.audio.pcm:
                raise RuntimeError(
                    "لم تصل بيانات صوتية من الميكروفون. تحقّق من أذونات ويندوز."
                )
        except Exception as exc:
            self.stop_audio(discard=True)
            self.mic_error(exc)
            return
        minutes, seconds = divmod(int(elapsed), 60)
        self.feedback.setStyleSheet(
            f"color:rgba(255,94,116,{int(202 + 52 * math.sin(elapsed * 6))});font-weight:bold;"
        )
        self.feedback.setText(
            f"● جارٍ التسجيل... {minutes}:{seconds:02d}  ·  اضغط على ■ للإيقاف والترجمة"
        )

    def stop_audio(self, discard=False):
        self.pulse.stop()
        self.voice_limit.stop()
        recorder, self.audio = self.audio, None
        self.mic.setText("🎙️")
        self.mic.setStyleSheet("")
        self.feedback.setStyleSheet("")
        self.controls()
        try:
            return recorder.stop(discard=discard)
        finally:
            cue((520, 60))

    def cancel_reply(self):
        self.reply_version += 1
        if self.audio is not None:
            self.stop_audio(discard=True)
            self.feedback.setText("أُلغي تسجيل الصوت.")
        self.reply_busy = False
        self.controls()

    def shutdown(self):
        if self.snip:
            self.snip.finish(None)
        self.follow.setChecked(False)
        self.cancel_reply()
        self.feedback.setText("الصق الرد المنسوخ بنفسك داخل اللعبة.")
        self.settings.setValue("chat/geometry", self.saveGeometry())
        self.settings.sync()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
