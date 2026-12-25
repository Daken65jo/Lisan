"""Windows sign-in task and explicit elevation requests for Lisan."""

import argparse
import ctypes
from pathlib import Path
import os
import subprocess
import sys

import pythoncom
import pywintypes
import win32api
import win32con
import win32event
import win32process
from win32com.shell import shell, shellcon
from PySide6.QtCore import QSettings

ROOT = Path(__file__).resolve().parent
PYTHONW = ROOT / ".venv" / "Scripts" / "pythonw.exe"
MAIN = ROOT / "main.py"
SCHTASKS = str(Path(win32api.GetSystemDirectory()) / "schtasks.exe")
TASK = "LisanAutoStart"


class Cancelled(Exception):
    pass


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def data_dir():
    base = Path(os.environ.get("APPDATA") or Path.home())
    path = base / "Lisan"
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings():
    return QSettings(QSettings.IniFormat, QSettings.UserScope, "Lisan", "settings")


def launch_command(*extra):
    if is_frozen():
        return [str(Path(sys.executable).resolve()), *extra]
    return [str(PYTHONW), str(MAIN), *extra]


def preferences(store):
    return (
        store.value("auto_start_windows", False, bool),
        store.value("run_as_admin", False, bool),
    )


def elevated():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def parse_flags(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--autostart", action="store_true")
    parser.add_argument("--no-relaunch", action="store_true")
    parser.add_argument("--restart-from", type=int, help=argparse.SUPPRESS)
    return parser.parse_known_args(argv)[0]


def should_elevate(flags, store):
    return not flags.no_relaunch and preferences(store)[1] and not elevated()


def relaunch(autostart=False, restart=False):
    extra = ["--no-relaunch"]
    if autostart:
        extra.append("--autostart")
    if restart:
        extra.extend(["--restart-from", str(os.getpid())])
    if is_frozen():
        executable = Path(sys.executable).resolve()
        target = str(executable)
        args = extra
        workdir = str(executable.parent)
    else:
        target = str(PYTHONW)
        args = [str(MAIN), *extra]
        workdir = str(ROOT)
    execute = ctypes.windll.shell32.ShellExecuteW
    execute.restype = ctypes.c_ssize_t
    execute.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    rc = execute(
        None,
        "runas",
        target,
        subprocess.list2cmdline(args),
        workdir,
        win32con.SW_SHOWNORMAL,
    )
    if rc <= 32:
        if rc == 5:
            raise Cancelled()
        raise OSError(rc, "Cannot start elevated Lisan")


def wait_for_restart(pid):
    # The original process owns the single-instance pipe and global hotkeys.
    try:
        handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
    except pywintypes.error as exc:
        if exc.winerror == 87:
            return
        raise
    try:
        win32event.WaitForSingleObject(handle, 10000)
    finally:
        handle.Close()


def task_args(enabled, admin):
    if not enabled:
        return ["/Delete", "/TN", TASK, "/F"]
    command = subprocess.list2cmdline(launch_command("--autostart"))
    return [
        "/Create",
        "/TN",
        TASK,
        "/TR",
        command,
        "/SC",
        "ONLOGON",
        "/RL",
        "HIGHEST" if admin else "LIMITED",
        "/RU",
        win32api.GetUserNameEx(2),
        "/IT",
        "/F",
    ]


def elevated_task(args):
    # Wait for schtasks itself, since accepting UAC does not guarantee registration.
    try:
        info = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
            lpVerb="runas",
            lpFile=SCHTASKS,
            lpParameters=subprocess.list2cmdline(args),
            nShow=win32con.SW_HIDE,
        )
    except pywintypes.error as exc:
        if exc.winerror == 1223:
            raise Cancelled() from exc
        raise
    handle = info["hProcess"]
    try:
        win32event.WaitForSingleObject(handle, win32event.INFINITE)
        return win32process.GetExitCodeProcess(handle)
    finally:
        handle.Close()


def missing_task():
    import win32com.client

    try:
        service = win32com.client.Dispatch("Schedule.Service")
        service.Connect()
        service.GetFolder("\\").GetTask(TASK)
    except pywintypes.com_error as exc:
        code = exc.excepinfo[5] if exc.excepinfo else exc.hresult
        return (code & 0xFFFFFFFF) == 0x80070002
    return False


def apply_task(enabled, admin):
    args = task_args(enabled, admin)
    pythoncom.CoInitialize()
    try:
        privileged = elevated()
        if privileged or not (enabled and admin):
            result = subprocess.run(
                [SCHTASKS, *args],
                creationflags=subprocess.CREATE_NO_WINDOW,
                capture_output=True,
                timeout=30,
            )
            if result.returncode == 0 or (not enabled and missing_task()):
                return
            if privileged:
                raise RuntimeError("Task Scheduler rejected change")
        # Limited logon tasks and edits to previously elevated tasks can also require consent.
        if elevated_task(args) != 0:
            raise RuntimeError("Task Scheduler rejected elevated change")
    finally:
        pythoncom.CoUninitialize()
