from PySide6.QtCore import Qt, Signal
from hotkeys import ChordRecorder, parse_chord
from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QLineEdit,
    QSlider,
    QCheckBox,
    QTabWidget,
    QGridLayout,
)
import win32crypt
from resources import app_icon, logo_pixmap
import startup
import gemini

DEFAULT = ["Alt+R", "Alt+T", "Alt+F", "Alt+H", "Alt+Q", "Alt+M", "Alt+V"]
STYLE = """
QWidget {background:#10141e;color:#eff3ff;font: 11pt 'Segoe UI';}
QLabel#title {font: bold 21pt 'Segoe UI';}
QLabel#status {color:#69e4c5;font-weight:600;}
QLabel#hint {color:#acb8cd;}
QTabWidget::pane {border:0;}
QTabBar::tab {padding:9px 11px;color:#98a6bf;border-bottom:2px solid #283248;}
QTabBar::tab:selected {color:#6ee7ce;border-color:#6ee7ce;}
QPushButton,QComboBox,QLineEdit {padding:8px;background:#1c2434;border:1px solid #34405a;border-radius:7px;}
QPushButton:hover,QComboBox:hover,QLineEdit:focus {border-color:#66dfc5;}
QPushButton#primary {background:#68e2c6;color:#101927;font-weight:bold;}
QPushButton#primary:hover {background:#93f3df;}
QSlider::groove:horizontal {background:#36415a;height:5px;border-radius:2px;}
QSlider::handle:horizontal {background:#72e6ca;width:16px;margin:-6px 0;border-radius:8px;}
"""


class Panel(QWidget):
    action = Signal(int)
    changed = Signal()
    disable = Signal(int)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("لِسان | مترجم الألعاب")
        self.setWindowIcon(app_icon())
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(510)
        s = self.settings = startup.settings()
        gemini.migrate_settings(s)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 22)
        outer.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(10)
        logo = logo_pixmap(34)
        if not logo.isNull():
            self.logo = QLabel()
            self.logo.setPixmap(logo)
            self.logo.setFixedSize(34, 34)
            head.addWidget(self.logo)
        head.addWidget(QLabel("لِسان", objectName="title"))
        self.status = QLabel("جاهز", objectName="status")
        head.addStretch()
        head.addWidget(self.status)
        outer.addLayout(head)
        tabs = QTabWidget()
        outer.addWidget(tabs)

        def tab(title):
            page = QWidget()
            tabs.addTab(page, title)
            col = QVBoxLayout(page)
            col.setSpacing(11)
            return col

        def menu(col, title, name, choices):
            col.addWidget(QLabel(title))
            combo = QComboBox()
            combo.addItems(choices)
            combo.setCurrentIndex(s.value(name, 0, int))
            combo.currentIndexChanged.connect(lambda i: s.setValue(name, i))
            col.addWidget(combo)
            return combo

        def button(col, title, index):
            b = QPushButton(title)
            b.clicked.connect(lambda: self.action.emit(index))
            col.addWidget(b)
            return b

        home = tab("الترجمة")
        self.mode = menu(
            home,
            "وضع الترجمة",
            "mode",
            ["منطقة محددة تلقائيًا", "منطقة محددة يدويًا", "الشاشة كاملة في موضع النص"],
        )
        self.cont = QCheckBox("تحديث الشاشة الكاملة تلقائيًا")
        self.cont.setChecked(s.value("continuous", False, bool))
        self.cont.toggled.connect(lambda v: s.setValue("continuous", v))
        home.addWidget(self.cont)
        self.place = menu(
            home,
            "موضع الترجمة للمنطقة المحددة",
            "place",
            ["فوق النص الأصلي", "بطاقة أسفل الشاشة", "بطاقة في موضع مخصّص"],
        )
        self.position = button(home, "تحديد موضع البطاقة وعرضها بالسحب", 4)
        self.quick = button(home, "الترجمة السريعة", 9)
        row = QHBoxLayout()
        home.addLayout(row)
        self.select = button(row, "تحديد المنطقة", 0)
        button(row, "ترجمة الآن", 5).setObjectName("primary")
        button(row, "إخفاء وإيقاف", 3)
        self.chat = QPushButton("ترجمة الشات مع الرد (مساعد الألعاب)")
        home.addWidget(self.chat)
        self.legend = QLabel(objectName="hint")
        self.legend.setWordWrap(True)
        home.addWidget(self.legend)
        home.addStretch()
        look = tab("العرض")
        self.ocr = menu(
            look,
            "التعرّف على النص",
            "ocr",
            ["سريع جداً (Windows OCR)", "دقة عالية (RapidOCR)"],
        )
        if not s.contains("interval50"):
            old = s.value("interval", 7, int)
            s.setValue("interval50", 7 if old == 7 else old * 2)
        for name, title, low, high, default in [
            ("font_size", "حجم الخط", 14, 44, 23),
            ("alpha", "عتامة البطاقة", 35, 100, 88),
            ("interval50", "الفاصل بين عمليات المسح", 4, 100, 7),
        ]:
            label = QLabel()
            slider = QSlider(Qt.Horizontal)
            slider.setRange(low, high)

            def update(v, n=name, t=title, l=label):
                unit = (
                    f"{v / 20:.2f} ثانية"
                    if n == "interval50"
                    else str(v) + ("%" if n == "alpha" else " بكسل")
                )
                l.setText(f"{t}   ·   {unit}")
                s.setValue(n, v)
                self.changed.emit()

            slider.valueChanged.connect(update)
            slider.setValue(s.value(name, default, int))
            update(slider.value())
            setattr(self, "interval" if name == "interval50" else name, slider)
            look.addWidget(label)
            look.addWidget(slider)
        look.addStretch()
        api = tab("المحرّك")
        self.engine = menu(
            api,
            "خدمة الترجمة",
            "engine",
            [
                "ترجمة Google المجانية",
                gemini.LABELS[1],
                "OpenAI GPT-4o mini",
                gemini.LABELS[3],
            ],
        )
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setLayoutDirection(Qt.LeftToRight)
        self.key.setPlaceholderText("مفتاح واجهة البرمجة")
        api.addWidget(self.key)
        self.helper = QLabel(
            "يمكنك الحصول على مفتاح مجاني من Google AI Studio (aistudio.google.com/apikey)",
            objectName="hint",
        )
        self.helper.setWordWrap(True)
        api.addWidget(self.helper)
        self.key.textEdited.connect(self.save_key)
        self.engine.currentIndexChanged.connect(self.load_key)
        self.load_key()
        self.test = button(api, "اختبار الاتصال", 6)
        self.connection_status = QLabel(objectName="hint")
        self.connection_status.setWordWrap(True)
        self.connection_status.hide()
        api.addWidget(self.connection_status)
        self.engine.currentIndexChanged.connect(self.connection_status.hide)
        self.key.textEdited.connect(self.connection_status.hide)
        button(api, "مسح ذاكرة الترجمات المحلية", 7)
        note = QLabel(
            "يُستخرج النص على جهازك. تُرسل النصوص غير المحفوظة إلى الخدمة المختارة. تستخدم الترجمة المجانية خدمة MyMemory عند تعذّر الترجمة عبر Google. قد تترتب رسوم على استخدام خدمات الذكاء الاصطناعي.",
            objectName="hint",
        )
        note.setWordWrap(True)
        api.addWidget(note)
        api.addStretch()
        keys = tab("الاختصارات")
        grid = QGridLayout()
        keys.addLayout(grid)
        self.edits = []
        self.names = [
            "تحديد المنطقة",
            "ترجمة المنطقة أو إخفاؤها",
            "ترجمة الشاشة",
            "إخفاء الكل وإيقاف المتابعة",
            "الترجمة السريعة",
            "إظهار / إخفاء قائمة لسان",
            "تسجيل رد صوتي سريع (مايك)",
        ]
        for i, name in enumerate(self.names):
            binding = s.value(f"k{i}", DEFAULT[i])
            # Preserve an existing custom Alt+V assignment during migration.
            if (
                i == 6
                and not s.contains("k6")
                and any(
                    e.text() != "Unknown"
                    and set(parse_chord(e.text())) == set(parse_chord(binding))
                    for e in self.edits
                )
            ):
                binding = ""
            edit = ChordRecorder(binding)
            edit.setAccessibleName(name)
            clear = QPushButton("✕")
            clear.setAccessibleName("تعطيل اختصار " + name)
            clear.setFixedWidth(38)
            clear.clicked.connect(lambda checked=False, j=i: self.disable.emit(j))
            grid.addWidget(clear, i, 2)
            self.edits.append(edit)
            grid.addWidget(QLabel(name), i, 0)
            grid.addWidget(edit, i, 1)
        self.shortcut_error = QLabel()
        self.shortcut_error.setStyleSheet("color:#ffb8ad")
        self.shortcut_error.setWordWrap(True)
        self.shortcut_error.hide()
        keys.addWidget(self.shortcut_error)
        button(keys, "حفظ الاختصارات", 8)
        tip = QLabel(
            "إذا كانت اللعبة تعمل بصلاحيات المسؤول، فاختر «تشغيل كمسؤول» عند فتح «لسان» لضمان عمل الاختصارات وإخفاء الترجمة بالنقر.",
            objectName="hint",
        )
        tip.setWordWrap(True)
        keys.addWidget(tip)
        keys.addStretch()
        system = tab("الإعدادات")
        self.auto_start_windows = QCheckBox("تشغيل لسان تلقائياً مع بدء تشغيل ويندوز")
        self.run_as_admin = QCheckBox("التشغيل كمسؤول تلقائياً (مطلوب لبعض الألعاب)")
        self.startup_boxes = (self.auto_start_windows, self.run_as_admin)
        for box, value in zip(self.startup_boxes, startup.preferences(s)):
            box.setChecked(value)
            system.addWidget(box)
        hint = QLabel(
            "عند تسجيل الدخول إلى ويندوز، يبدأ لسان في منطقة الإعلام دون فتح النافذة. ينطبق تغيير الصلاحيات على التشغيل التالي.",
            objectName="hint",
        )
        hint.setWordWrap(True)
        system.addWidget(hint)
        system.addSpacing(10)
        privilege = QHBoxLayout()
        self.privilege = QLabel()
        privilege.addWidget(self.privilege)
        privilege.addStretch()
        self.restart_admin = QPushButton("إعادة التشغيل كمسؤول الآن")
        self.restart_admin.setStyleSheet("padding: 5px 9px; font-size: 10pt;")
        privilege.addWidget(self.restart_admin)
        system.addLayout(privilege)
        self.startup_status = QLabel(objectName="hint")
        self.startup_status.setWordWrap(True)
        system.addWidget(self.startup_status)
        system.addStretch()
        self.update_privilege()
        tabs.currentChanged.connect(self.update_privilege)
        self.mode.currentIndexChanged.connect(self.controls)
        self.place.currentIndexChanged.connect(self.controls)
        self.controls()

    def update_privilege(self):
        admin = startup.elevated()
        self.privilege.setText(
            "الحالة الحالية: يعمل بصلاحية مسؤول ✓"
            if admin
            else "الحالة الحالية: وضع عادي"
        )
        self.privilege.setStyleSheet("color:#69e4a1" if admin else "")
        self.restart_admin.setVisible(not admin)

    def controls(self):
        full = self.mode.currentIndex() == 2
        self.cont.setEnabled(full)
        self.place.setEnabled(not full)
        self.position.setEnabled(not full and self.place.currentIndex() == 2)

    def load_key(self):
        i = self.engine.currentIndex()
        self.helper.setVisible(i in (1, 3))
        if i == 3:
            i = 1
        self.key.setEnabled(bool(i))
        blob = self.settings.value(f"secret{i}")
        try:
            raw = (
                win32crypt.CryptUnprotectData(bytes(blob), None, None, None, 0)[
                    1
                ].decode()
                if blob
                else ""
            )
            self.key.setText(raw.strip())
            if raw != raw.strip():
                self.save_key(raw.strip())
        except Exception:
            self.key.clear()

    def save_key(self, key):
        from PySide6.QtCore import QByteArray

        self.settings.setValue(
            f"secret{1 if self.engine.currentIndex() == 3 else self.engine.currentIndex()}",
            QByteArray(
                win32crypt.CryptProtectData(
                    key.strip().encode(), None, None, None, None, 0
                )
            ),
        )

    def closeEvent(self, e):
        e.ignore()
        self.hide()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self.hide_minimized)

    def hide_minimized(self):
        if self.isMinimized():
            self.hide()
