"""Physical Windows keyboard chords shared by the recorder and global monitor."""

import ctypes

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit


VOICE_REPLY = 11
HOTKEY_ACTIONS = (0, 1, 2, 3, 9, 10, VOICE_REPLY)
DUPLICATE = "هذا الاختصار مستخدم بالفعل في خيار آخر داخل لسان"
INVALID = "تعذّر التعرّف على أحد المفاتيح. سجّل الاختصار من جديد."

LABELS = {
    **{vk: chr(vk) for vk in range(0x30, 0x3A)},
    **{vk: chr(vk) for vk in range(0x41, 0x5B)},
    **{0x60 + i: f"Num{i}" for i in range(10)},
    **{0x70 + i: f"F{i + 1}" for i in range(24)},
    0x08: "Backspace",
    0x09: "Tab",
    0x0C: "Clear",
    0x0D: "Enter",
    0x10: "Shift",
    0x11: "Ctrl",
    0x12: "Alt",
    0x13: "Pause",
    0x14: "CapsLock",
    0x1B: "Escape",
    0x20: "Space",
    0x21: "PageUp",
    0x22: "PageDown",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2C: "PrintScreen",
    0x2D: "Insert",
    0x2E: "Delete",
    0x5B: "Win",
    0x5C: "RightWin",
    0x5D: "Menu",
    0x6A: "Num*",
    0x6B: "Num+",
    0x6C: "NumSeparator",
    0x6D: "Num-",
    0x6E: "Num.",
    0x6F: "Num/",
    0x90: "NumLock",
    0x91: "ScrollLock",
    0xA6: "BrowserBack",
    0xA7: "BrowserForward",
    0xA8: "BrowserRefresh",
    0xA9: "BrowserStop",
    0xAA: "BrowserSearch",
    0xAB: "BrowserFavorites",
    0xAC: "BrowserHome",
    0xAD: "Mute",
    0xAE: "VolumeDown",
    0xAF: "VolumeUp",
    0xB0: "NextTrack",
    0xB1: "PreviousTrack",
    0xB2: "MediaStop",
    0xB3: "PlayPause",
    0xB4: "Mail",
    0xBA: "Semicolon",
    0xBB: "Equals",
    0xBC: "Comma",
    0xBD: "Minus",
    0xBE: "Period",
    0xBF: "Slash",
    0xC0: "Backtick",
    0xDB: "LeftBracket",
    0xDC: "Backslash",
    0xDD: "RightBracket",
    0xDE: "Quote",
    0xE2: "OEM102",
}
# Windows exposes generic modifier states for both left and right variants.
MODIFIERS = {0xA0: 0x10, 0xA1: 0x10, 0xA2: 0x11, 0xA3: 0x11, 0xA4: 0x12, 0xA5: 0x12}
CODES = {label.lower(): vk for vk, label in LABELS.items()}
CODES.update({"meta": 0x5B, "esc": 0x1B, "ins": 0x2D, "del": 0x2E, "return": 0x0D})


def parse_chord(text):
    """Return ordered VKs. An explicitly cleared field is a disabled action."""
    if text == "":
        return ()
    remaining = text.strip().lower()
    codes = []
    while True:
        # Num+ consumes its own plus. A following key needs another separator.
        if remaining.startswith("num+"):
            token, remaining = "num+", remaining[4:]
        else:
            token, sep, tail = remaining.partition("+")
            remaining = sep + tail
        vk = CODES.get(token.strip())
        if vk is None:
            raise ValueError(INVALID)
        if vk not in codes:
            codes.append(vk)
        if not remaining:
            return tuple(codes)
        if not remaining.startswith("+"):
            raise ValueError(INVALID)
        remaining = remaining[1:].lstrip()


def format_chord(codes):
    return "+".join(LABELS[vk] for vk in codes)


class ChordRecorder(QLineEdit):
    def __init__(self, binding):
        super().__init__()
        self.setReadOnly(True)
        self.setLayoutDirection(Qt.LeftToRight)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setPlaceholderText("غير معيّن")
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.setFocusPolicy(Qt.ClickFocus)
        self.pressed_vks = set()
        self.active_chord = []
        try:
            self.setText(format_chord(parse_chord(binding)))
        except ValueError:
            self.setText("Unknown")

    def event(self, event):
        kind = event.type()
        if kind == QEvent.ShortcutOverride:
            event.accept()
            return True
        if kind not in (QEvent.KeyPress, QEvent.KeyRelease):
            return super().event(event)
        event.accept()
        if event.isAutoRepeat():
            return True
        raw = event.nativeVirtualKey()
        vk = MODIFIERS.get(raw, raw)
        if kind == QEvent.KeyPress:
            if not self.pressed_vks:
                self.active_chord.clear()
            self.pressed_vks.add(raw)
            if vk not in self.active_chord:
                self.active_chord.append(vk)
            self.setText(
                "+".join(LABELS.get(code, "Unknown") for code in self.active_chord)
            )
        elif raw in self.pressed_vks:
            self.pressed_vks.remove(raw)
            if not self.pressed_vks:
                self.active_chord.clear()
                self.editingFinished.emit()
        return True

    def focusOutEvent(self, event):
        self.pressed_vks.clear()
        self.active_chord.clear()
        super().focusOutEvent(event)


class Hotkeys(QObject):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.active = {}
        self.down = set()
        self.watched = set()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)

    def configure(self, bindings):
        candidate = {}
        for action, text in zip(HOTKEY_ACTIONS, bindings, strict=True):
            chord = frozenset(parse_chord(text))
            if not chord:
                continue
            if chord in candidate:
                raise ValueError(DUPLICATE)
            candidate[chord] = action
        self.active = candidate
        self.refresh()

    def refresh(self):
        self.watched = set().union(*self.active)
        self.down = self.matches()
        if self.active:
            self.timer.start()
        else:
            self.timer.stop()

    def matches(self):
        state = ctypes.windll.user32.GetAsyncKeyState
        pressed = {vk for vk in self.watched if state(vk) & 0x8000}
        return {chord for chord in self.active if chord <= pressed}

    def poll(self):
        current = self.matches()
        rising = current - self.down
        self.down = current
        # Track held chords during recording so leaving the field cannot replay them.
        focus = QApplication.focusWidget()
        if (
            not rising
            or isinstance(focus, ChordRecorder)
            or (focus and focus.property("chatComposer"))
        ):
            return
        actions = [action for chord, action in self.active.items() if chord in rising]
        for action in actions:
            self.callback(action)

    def disable(self, index):
        self.active = {
            chord: action
            for chord, action in self.active.items()
            if action != HOTKEY_ACTIONS[index]
        }
        self.refresh()

    def close(self):
        self.active.clear()
        self.refresh()
