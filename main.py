import ctypes
import logging
import os
import sys
import threading
import time
import unicodedata
from difflib import SequenceMatcher

from PySide6.QtCore import (
    Qt,
    QObject,
    Signal,
    QTimer,
    QRect,
)
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from overlay import DesktopOverlay, Snip, ClickDismiss
from desktop import monitors, anchor
from panel import Panel
from resources import app_icon
import startup
import gemini

from hotkeys import Hotkeys, HOTKEY_ACTIONS, VOICE_REPLY, format_chord, parse_chord

LOG = startup.data_dir()


def normalized(blocks):
    text = " ".join(s for _, s in blocks)
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def similar(previous, current):
    return bool(
        previous
        and (
            previous == current
            or SequenceMatcher(None, previous, current).ratio() >= 0.88
        )
    )


def settle(blocks, read_next, cancelled):
    """Confirm a candidate after a quiet period, extending it while text grows."""
    while blocks and not cancelled():
        time.sleep(0.250)
        if cancelled():
            return []
        newer = read_next()
        before, after = normalized(blocks), normalized(newer)
        if len(after) <= len(before) or not after.startswith(before):
            return newer
        blocks = newer
    return []


class Controller(QObject):
    done = Signal(int, object, str)
    progress = Signal(int)
    captured = Signal(int, object)
    settled = Signal(int, object)
    message = Signal(str)
    tested = Signal(str)

    task_finished = Signal(object, str)

    def __init__(self, app, autostart=False):
        super().__init__()
        self.app = app
        self.p = p = Panel()
        self.task_finished.connect(self.finish_task)
        for box in p.startup_boxes:
            box.clicked.connect(self.update_startup)
        p.restart_admin.clicked.connect(self.restart_admin)
        self.overlay = DesktopOverlay()
        self.chat = None
        p.chat.clicked.connect(self.open_chat)
        self.quick = False
        self.poller = ClickDismiss()
        self.poller.clicked.connect(self.dismiss)
        app.aboutToQuit.connect(self.poller.stop)
        self.reading = False
        self.frame = None
        self.empty_count = 0
        self.captured.connect(self.receive)
        self.settled.connect(self.update_frame)
        p.disable.connect(self.disable)
        self.region = self.custom = self.snip = self.items = None
        self.screen = None
        self.full = self.busy = self.auto = self.pending = False
        self.generation = 0
        self.vision = None
        self.init_lock = threading.Lock()
        self.displayed = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.scan)
        self.done.connect(self.complete)
        self.progress.connect(self.translating)
        self.message.connect(p.status.setText)
        self.tested.connect(self.test_result)
        p.changed.connect(self.refresh)
        p.action.connect(self.action)
        for signal in (
            p.mode.currentIndexChanged,
            p.ocr.currentIndexChanged,
            p.engine.currentIndexChanged,
            p.cont.toggled,
            p.key.textEdited,
        ):
            signal.connect(self.stop)
        p.place.currentIndexChanged.connect(self.refresh)
        icon = app_icon()
        app.setWindowIcon(icon)
        p.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        self.menu = QMenu()
        self.menu.addAction("فتح لِسان", self.show)
        self.menu.addAction("إخفاء الترجمة", self.stop)
        self.menu.addAction("خروج", app.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.setToolTip("لِسان")
        self.tray.activated.connect(self.activated)
        self.tray.show()
        self.keys = Hotkeys(self.action)
        app.aboutToQuit.connect(self.keys.close)
        self.action(8)
        self.refresh()
        if not autostart:
            p.show()
        threading.Thread(target=self.warmup, daemon=True).start()

    def chat_assistant(self):
        from chat_window import ChatWindow

        if self.chat is None:
            self.chat = ChatWindow(self.p)
            self.app.aboutToQuit.connect(self.chat.shutdown)
            self.chat.background_error.connect(
                lambda reason: self.tray.showMessage("لِسان | الرد الصوتي", reason)
            )
        return self.chat

    def open_chat(self):
        self.chat_assistant()
        self.chat.showNormal()
        self.chat.raise_()
        self.chat.activateWindow()

    def update_startup(self):
        p = self.p
        values = tuple(box.isChecked() for box in p.startup_boxes)
        if not values[0] and not startup.preferences(p.settings)[0]:
            self.finish_task(values, "")
            return
        for widget in (*p.startup_boxes, p.restart_admin):
            widget.setEnabled(False)
        p.startup_status.setText("جارٍ تحديث إعدادات بدء التشغيل…")
        threading.Thread(target=self.change_task, args=(values,), daemon=True).start()

    def change_task(self, values):
        error = ""
        try:
            startup.apply_task(*values)
        except startup.Cancelled:
            error = "أُلغيت الموافقة على طلب الصلاحيات. لم تتغيّر الإعدادات."
        except Exception:
            logging.exception("Task Scheduler update failed")
            error = (
                "تعذّر تحديث مهمة بدء التشغيل. تحقّق من صلاحياتك ومن خدمة جدولة المهام."
            )
        self.task_finished.emit(values, error)

    def finish_task(self, values, error):
        p = self.p
        if error:
            values = startup.preferences(p.settings)
            self.tray.showMessage("لِسان", error, QSystemTrayIcon.Warning, 4000)
        else:
            for name, value in zip(("auto_start_windows", "run_as_admin"), values):
                p.settings.setValue(name, value)
            p.settings.sync()
        for box, value in zip(p.startup_boxes, values):
            box.setChecked(value)
            box.setEnabled(True)
        p.restart_admin.setEnabled(True)
        p.startup_status.setText(error or "حُفظت إعدادات التشغيل.")

    def restart_admin(self):
        self.p.settings.sync()
        try:
            startup.relaunch(restart=True)
        except startup.Cancelled:
            self.p.startup_status.setText(
                "أُلغيت إعادة التشغيل. يستمر لسان في الوضع العادي."
            )
        except Exception:
            logging.exception("Elevation failed")
            self.p.startup_status.setText("تعذّرت إعادة التشغيل بصلاحية مسؤول.")
        else:
            self.app.quit()

    def warmup(self):
        with self.init_lock:
            if self.vision is None:
                try:
                    from vision import Vision

                    self.vision = Vision()
                except Exception:
                    logging.exception("OCR initialization failed")

    def activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show()

    def show(self):
        self.p.showNormal()
        self.p.raise_()
        self.p.activateWindow()

    def disable(self, index):
        self.p.shortcut_error.hide()
        self.keys.disable(index)
        self.p.edits[index].clear()
        self.p.settings.setValue(f"k{index}", "")
        self.p.settings.sync()
        self.legend()

    def legend(self):
        p = self.p
        labels = []
        for j, name in enumerate(p.names):
            key = p.settings.value(f"k{j}", "")
            if key and HOTKEY_ACTIONS[j] in self.keys.active.values():
                labels.append(f"{name}  \u2066{key}\u2069")
        p.legend.setText("   ·   ".join(labels))

    def dismiss(self):
        if self.quick and self.overlay.isVisible():
            self.stop()

    def stop(self):
        self.quick = False
        self.poller.stop()
        self.displayed = None
        self.empty_count = 0
        self.frame = self.latest = None
        self.reading = False
        self.generation += 1
        self.pending = self.auto = False
        self.timer.stop()
        self.items = None
        self.overlay.hide()
        self.p.status.setText("جاهز")

    def action(self, i):
        p = self.p
        if i == VOICE_REPLY:
            self.chat_assistant().microphone()
            return
        if i == 10:
            if p.isVisible() and not p.isMinimized():
                p.hide()
            else:
                self.show()
            return
        if self.chat and self.chat.snip:
            if i == 3:
                self.chat.snip.finish(None)
            return
        if self.snip:
            if i == 3:
                self.snip.finish(None)
            return
        if i == 8:
            try:
                bindings = [format_chord(parse_chord(edit.text())) for edit in p.edits]
                self.keys.configure(bindings)
            except ValueError as error:
                p.shortcut_error.setText(str(error))
                p.shortcut_error.show()
                return
            p.shortcut_error.hide()
            for j, binding in enumerate(bindings):
                p.settings.setValue(f"k{j}", binding)
            p.settings.sync()
            self.legend()
            p.status.setText("جاهز")
            return
        if i in (6, 7):
            if i == 6:
                p.test.setEnabled(False)
                p.connection_status.hide()
            p.status.setText("جارٍ التنفيذ…")
            threading.Thread(
                target=self.service,
                args=(i, p.engine.currentIndex(), p.key.text().strip()),
                daemon=True,
            ).start()
            return
        if i == 3 or (
            i == 1 and not self.full and (self.auto or self.overlay.isVisible())
        ):
            self.stop()
            return
        self.stop()
        if i == 5:
            i = 2 if p.mode.currentIndex() == 2 else 1
        if i == 1 and (not self.region or self.region[0] not in self.app.screens()):
            i = 0
        cursor_screen = self.app.screenAt(QCursor.pos()) or self.app.primaryScreen()
        if i in (0, 4, 9):
            self.panel_was_visible = p.isVisible()
            p.hide()
            if i == 0 and p.mode.currentIndex() == 2:
                p.mode.setCurrentIndex(0)
            self.snip = Snip(cursor_screen)
            self.snip.selected.connect(lambda box: self.selected(i, box))
            return
        self.full = i == 2
        if self.full:
            self.screen = cursor_screen
            self.box = next(m.pixels for m in monitors() if m.screen == self.screen)
            self.auto = p.cont.isChecked()
        else:
            self.screen, self.box = self.region
            self.auto = p.mode.currentIndex() == 0
        if p.screen() == self.screen:
            p.hide()
        self.begin()

    def begin(self):
        self.p.status.setText("جارٍ المسح…")
        token = self.generation
        QTimer.singleShot(
            110, lambda: self.scan() if token == self.generation else None
        )

    def selected(self, i, box):
        self.snip = None
        if box:
            displays = monitors()
            screen = anchor(box, displays).screen
            if (
                self.panel_was_visible
                and i != 4
                and not any(
                    m.screen == self.p.screen() and m.pixels.intersects(box)
                    for m in displays
                )
            ):
                self.p.setAttribute(Qt.WA_ShowWithoutActivating, True)
                self.p.show()
                self.p.setAttribute(Qt.WA_ShowWithoutActivating, False)
        if i == 9:
            if box:
                self.quick = True
                self.full = self.auto = False
                self.screen, self.box = screen, box
                self.begin()
        elif i == 4:
            if box:
                self.custom = (screen, box)
            self.show()
        elif box:
            self.region = (screen, box)
            if self.p.mode.currentIndex() == 0:
                self.action(1)

    def service(self, i, engine, key):
        try:
            import translate

            if i == 7:
                translate.clear()
                self.message.emit("مُسحت الترجمات المحفوظة")
            else:
                result = translate.remote(engine, key, ["Increase damage by 15%."])
                if not result or not result[0]:
                    raise ValueError
                self.tested.emit("نجح الاتصال")
        except Exception as exc:
            if i == 6:
                self.tested.emit(
                    gemini.connection_error(exc)
                    if engine in gemini.MODELS
                    else "تعذّر الاتصال. تحقّق من الشبكة والمفتاح"
                )
            else:
                self.message.emit("تعذّر مسح الذاكرة")

    def test_result(self, msg):
        self.p.test.setEnabled(True)
        self.p.connection_status.setText(msg)
        self.p.connection_status.show()
        self.p.status.setText(msg)

    def refresh(self):
        p = self.p
        self.timer.setInterval(p.interval.value() * 50)
        if self.items and self.screen in self.app.screens():
            displays = monitors()
            if self.full or self.quick or p.place.currentIndex() == 0:
                self.overlay.display(
                    displays, self.items, p.font_size.value(), p.alpha.value()
                )
            else:
                target = self.screen
                w, h = target.size().width(), target.size().height()
                box = QRect(w // 5, int(h * 0.78), 3 * w // 5, 100)
                if (
                    p.place.currentIndex() == 2
                    and self.custom
                    and self.custom[0] in self.app.screens()
                ):
                    target, physical = self.custom
                    box = next(
                        m.local(physical) for m in displays if m.screen == target
                    )
                cards = [(box, " ".join(text for _, text in self.items))]
                self.overlay.render(
                    [(target, cards, False)], p.font_size.value(), p.alpha.value()
                )
            if self.quick:
                self.poller.start()
            if not self.overlay.excluded and self.auto:
                self.auto = False
                self.generation += 1
                self.pending = self.reading = False
                self.timer.stop()
                self.tray.showMessage(
                    "لِسان", "توقّف التحديث التلقائي لتعذّر استبعاد البطاقة من الالتقاط."
                )

    def scan(self):
        if self.reading or (self.busy and self.frame is not None):
            return
        if self.screen not in self.app.screens():
            self.stop()
            return
        rect = self.box.getRect()
        self.reading = True
        self.capture_rect = rect
        # Confirm an empty OCR result even when the underlying frame is static.
        last = None if self.empty_count else self.frame
        threading.Thread(
            target=self.capture,
            args=(self.generation, rect, last),
            daemon=True,
        ).start()

    def capture(self, token, rect, last):
        try:
            from vision import capture, signature, difference

            gray = capture(rect)
            small = signature(gray)
            delta = difference(last, small)
            if last is not None and delta * small.size < 12:
                self.captured.emit(token, False)
                return
            self.captured.emit(token, (small, gray))
        except Exception as exc:
            logging.error("Capture: %s", type(exc).__name__)
            self.captured.emit(token, None)

    def update_frame(self, token, frame):
        if token == self.generation:
            self.frame = frame

    def receive(self, token, frame):
        if token != self.generation:
            return
        self.reading = False
        if frame is None:
            if self.auto and self.items:
                self.p.status.setText("تعذّر التقاط الشاشة")
                return
            self.stop()
            self.tray.showMessage("لِسان", "تعذّر التقاط الشاشة")
            return
        if self.auto and not self.timer.isActive():
            self.timer.start()
        if frame is False:
            return
        self.frame, gray = frame
        self.latest = gray
        self.pending = True
        self.submit()

    def submit(self):
        if self.busy or not self.pending or self.frame is None:
            return
        if self.screen not in self.app.screens():
            self.stop()
            return
        p = self.p
        args = (
            self.generation,
            self.latest,
            1,  # OCR and selections both use absolute physical pixels.
            self.full,
            p.ocr.currentIndex() == 0,
            p.engine.currentIndex(),
            p.key.text().strip(),
            self.box.topLeft(),
            self.displayed,
            self.capture_rect if self.auto else None,
        )
        self.busy = True
        self.pending = False
        if not self.items:
            p.status.setText("جارٍ المسح…")
        threading.Thread(target=self.process, args=args, daemon=True).start()

    def process(
        self, token, gray, d, full, fast, engine, key, origin, displayed, watch_rect
    ):
        try:
            import translate
            from vision import group, capture, signature, difference

            self.warmup()
            if token != self.generation:
                self.done.emit(token, [], "")
                return

            def recognize(frame):
                return group(self.vision.read(frame, not full, fast))

            blocks = recognize(gray)
            if watch_rect and blocks and not similar(displayed, normalized(blocks)):
                last = signature(gray)
                latest = blocks

                def read_next():
                    nonlocal last, latest
                    frame = capture(watch_rect)
                    small = signature(frame)
                    if difference(last, small) * small.size >= 12:
                        last = small
                        latest = recognize(frame)
                    return latest

                blocks = settle(blocks, read_next, lambda: token != self.generation)
                self.settled.emit(token, last)
        except Exception as exc:
            logging.error("OCR: %s", type(exc).__name__)
            self.done.emit(token, None, "تعذّر التقاط الشاشة أو قراءة النص")
            return
        try:
            if token != self.generation or not blocks:
                self.done.emit(token, [], "لم يُعثر على نص إنجليزي")
                return
            texts = [s for _, s in blocks]
            identity = normalized(blocks)
            if similar(displayed, identity):
                self.done.emit(token, (displayed, None), "")
                return
            values, cached = translate.translate(
                engine,
                key,
                texts,
                lambda: self.progress.emit(token),
                lambda: token != self.generation,
            )
            items = [
                (QRect(*(round(n / d) for n in box)).translated(origin), v)
                for (box, _), v in zip(blocks, values)
            ]
            self.done.emit(
                token,
                (identity, items),
                "من الذاكرة المحلية" if cached else "تمّت الترجمة",
            )
        except Exception as exc:
            logging.error("Translation: %s", type(exc).__name__)
            self.done.emit(
                token, None, "تعذّرت الترجمة. تحقّق من الاتصال وإعدادات المحرّك"
            )

    def translating(self, token):
        if token == self.generation:
            self.p.status.setText("جارٍ الترجمة…")

    def complete(self, token, result, status):
        self.busy = False
        if token != self.generation:
            self.submit()
            return
        # Pixel changes queue the newest frame. They never cancel or erase a card.
        if result is None:
            self.empty_count = 0
            if self.auto and self.items:
                if not self.pending:
                    self.frame = None
                self.p.status.setText(status)
            else:
                self.stop()
                self.p.status.setText(status)
                self.tray.showMessage("لِسان", status)
        elif not result:
            if self.auto and self.items and self.empty_count < 2:
                self.empty_count += 1
            else:
                self.empty_count = 0
                self.displayed = self.items = None
                self.overlay.hide()
                self.p.status.setText(status)
                self.tray.setToolTip("لِسان • " + status)
                if not self.auto:
                    self.tray.showMessage("لِسان", status)
        else:
            self.empty_count = 0
            identity, items = result
            if identity != self.displayed:
                self.displayed, self.items = identity, items
                self.p.status.setText(status)
                self.tray.setToolTip("لِسان • " + status)
                self.refresh()
        self.submit()


if __name__ == "__main__":
    logging.basicConfig(filename=LOG / "app.log", level=logging.ERROR)
    sys.excepthook = lambda *exc: logging.error("UI exception", exc_info=exc)
    flags = startup.parse_flags(sys.argv[1:])
    if flags.restart_from and flags.no_relaunch:
        startup.wait_for_restart(flags.restart_from)
    warning = ""
    if startup.should_elevate(flags, startup.settings()):
        try:
            startup.relaunch(autostart=flags.autostart)
        except startup.Cancelled:
            warning = "أُلغي طلب الصلاحيات. يعمل لسان في الوضع العادي."
        except Exception:
            logging.exception("Could not relaunch as administrator")
            warning = "تعذّر التشغيل بصلاحية مسؤول. يعمل لسان في الوضع العادي."
        else:
            sys.exit(0)
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Lisan.GameTranslator.Desktop"
        )
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setLayoutDirection(Qt.RightToLeft)
    app.setQuitOnLastWindowClosed(False)
    from PySide6.QtNetwork import QLocalServer, QLocalSocket

    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    name = "LisanGame-Desktop-" + os.environ.get("USERNAME", "user")
    client = QLocalSocket()
    client.connectToServer(name)
    if client.waitForConnected(300):
        if not flags.autostart:
            client.write(b"show\n")
            client.flush()
            client.waitForBytesWritten(300)
        client.disconnectFromServer()
        sys.exit(0)
    if not server.listen(name):
        logging.error("Cannot open local instance server")
    controller = Controller(app, autostart=flags.autostart)
    if warning:
        controller.p.startup_status.setText(warning)
        controller.tray.showMessage("لِسان", warning)

    def restore_existing():
        while server.hasPendingConnections():
            peer = server.nextPendingConnection()

            def handle_request(socket=peer):
                if socket.canReadLine() and bytes(socket.readLine()) == b"show\n":
                    controller.show()

            peer.readyRead.connect(handle_request)
            peer.disconnected.connect(peer.deleteLater)
            handle_request()

    server.newConnection.connect(restore_existing)
    sys.exit(app.exec())
