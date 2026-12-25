"""No test modifies the Windows task list or requests elevation."""

import ctypes
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, call
import pywintypes
from PySide6.QtCore import QSettings, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QTabWidget
import startup
from main import Controller
from panel import Panel


class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "lisan.ini")
        factory = patch(
            "startup.settings", side_effect=lambda: QSettings(path, QSettings.IniFormat)
        )
        factory.start()
        self.addCleanup(factory.stop)
        self.store = startup.settings()

    def test_task_levels_and_delete(self):
        for level in ("LIMITED", "HIGHEST"):
            args = startup.task_args(True, level == "HIGHEST")
            self.assertEqual(args[:4], ["/Create", "/TN", "LisanAutoStart", "/TR"])
            self.assertEqual(args[5:9], ["/SC", "ONLOGON", "/RL", level])
            self.assertEqual(args[-2:], ["/IT", "/F"])
            self.assertIn("pythonw.exe", args[4])
            self.assertIn(str(startup.MAIN), args[4])
            self.assertTrue(args[4].endswith("--autostart"))
        self.assertEqual(
            startup.task_args(False, True), ["/Delete", "/TN", "LisanAutoStart", "/F"]
        )
        with (
            patch.object(startup, "PYTHONW", Path("C:/My Apps/pythonw.exe")),
            patch.object(startup, "MAIN", Path("C:/My Apps/main.py")),
        ):
            self.assertEqual(
                startup.task_args(True, False)[4],
                r'"C:\My Apps\pythonw.exe" "C:\My Apps\main.py" --autostart',
            )

    def test_single_prompt_and_cancel(self):
        with (
            patch("startup.elevated", return_value=False),
            patch("startup.subprocess.run") as run,
            patch.object(
                startup.shell,
                "ShellExecuteEx",
                side_effect=pywintypes.error(1223, "ShellExecuteEx", "Cancelled"),
            ) as prompt,
        ):
            with self.assertRaises(startup.Cancelled):
                startup.apply_task(True, True)
            run.assert_not_called()
            prompt.assert_called_once()
            self.assertEqual(prompt.call_args.kwargs["lpVerb"], "runas")
            self.assertIn("/RL HIGHEST", prompt.call_args.kwargs["lpParameters"])

    def test_cli_and_relaunch(self):
        standard = startup.parse_flags([])
        self.assertFalse(standard.autostart or standard.no_relaunch)
        flags = startup.parse_flags(["--autostart", "--no-relaunch"])
        self.assertTrue(flags.autostart and flags.no_relaunch)
        self.store.setValue("run_as_admin", True)
        with patch("startup.elevated", return_value=False):
            self.assertTrue(startup.should_elevate(standard, self.store))
            self.assertFalse(startup.should_elevate(flags, self.store))
        with patch("startup.elevated", return_value=True):
            self.assertFalse(startup.should_elevate(standard, self.store))
        with patch.object(
            ctypes.windll.shell32, "ShellExecuteW", return_value=33
        ) as execute:
            startup.relaunch(autostart=True)
            params = execute.call_args.args
            self.assertEqual(params[1], "runas")
            self.assertIn("--no-relaunch", params[3])
            self.assertIn("--autostart", params[3])
            execute.return_value = 5
            with self.assertRaises(startup.Cancelled):
                startup.relaunch(restart=True)

    def test_privilege_line(self):
        with patch("startup.elevated", return_value=False):
            p = Panel()
            self.assertFalse(p.restart_admin.isHidden())
            self.assertEqual(p.privilege.text(), "الحالة الحالية: وضع عادي")
        with patch("startup.elevated", return_value=True):
            p.update_privilege()
            self.assertTrue(p.restart_admin.isHidden())
            self.assertEqual(p.privilege.text(), "الحالة الحالية: يعمل بصلاحية مسؤول ✓")

    def test_tray_preferences_update_and_rollback(self):
        self.assertEqual(startup.preferences(self.store), (False, False))
        c = Controller(self.app, autostart=True)
        self.addCleanup(c.keys.close)
        self.addCleanup(c.tray.hide)
        self.assertFalse(c.p.isVisible())
        self.assertTrue(c.tray.isVisible())
        self.assertTrue(c.keys.active)
        tabs = c.p.findChild(QTabWidget)
        self.assertEqual(tabs.tabText(tabs.count() - 1), "الإعدادات")

        def click(box):
            loop = QEventLoop()
            timeout = QTimer()
            timeout.setSingleShot(True)
            timeout.timeout.connect(loop.quit)
            c.task_finished.connect(loop.quit)
            box.click()
            timeout.start(3000)
            loop.exec()
            c.task_finished.disconnect(loop.quit)
            self.assertTrue(timeout.isActive())
            self.assertTrue(box.isEnabled())

        with (
            patch("startup.apply_task") as task,
            patch.object(c.tray, "showMessage") as toast,
        ):
            click(c.p.auto_start_windows)
            self.assertEqual(startup.preferences(startup.settings()), (True, False))
            task.side_effect = startup.Cancelled
            click(c.p.run_as_admin)
            self.assertFalse(c.p.run_as_admin.isChecked())
            toast.assert_called_once()
            self.assertEqual(startup.preferences(startup.settings()), (True, False))
            task.side_effect = None
            click(c.p.run_as_admin)
            self.assertEqual(startup.preferences(startup.settings()), (True, True))
            self.assertTrue(all(b.isChecked() for b in Panel().startup_boxes))
            click(c.p.auto_start_windows)
            self.assertEqual(startup.preferences(startup.settings()), (False, True))
            c.p.run_as_admin.click()
            self.assertEqual(startup.preferences(startup.settings()), (False, False))
            self.assertEqual(
                task.call_args_list,
                [
                    call(True, False),
                    call(True, True),
                    call(True, True),
                    call(False, True),
                ],
            )

    def test_frozen_launch_and_icon_assets(self):
        import resources

        with (
            patch("startup.is_frozen", return_value=True),
            patch("startup.sys.executable", r"C:\My Apps\Lisan.exe"),
        ):
            self.assertEqual(
                startup.task_args(True, False)[4],
                r'"C:\My Apps\Lisan.exe" --autostart',
            )
            with patch.object(
                ctypes.windll.shell32, "ShellExecuteW", return_value=33
            ) as execute:
                startup.relaunch(autostart=True)
                params = execute.call_args.args
                self.assertEqual(params[2], r"C:\My Apps\Lisan.exe")
                self.assertEqual(params[3], "--no-relaunch --autostart")
                self.assertEqual(params[4], r"C:\My Apps")

        icon = resources.app_icon()
        self.assertFalse(icon.isNull())
        self.assertFalse(resources.logo_pixmap(34).isNull())
        panel = Panel()
        self.assertFalse(panel.windowIcon().isNull())
        self.assertEqual(panel.engine.currentIndex(), 0)
        self.assertEqual(panel.key.text(), "")
        self.assertEqual(startup.preferences(panel.settings), (False, False))


if __name__ == "__main__":
    unittest.main()
