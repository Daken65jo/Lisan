"""Locate bundled icon assets in both source and frozen executable layouts."""

from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap

ICON_SIZES = (32, 128, 256, 512)


def resource_root():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def asset_path(*parts):
    return resource_root().joinpath(*parts)


def app_icon():
    icon = QIcon()
    ico = asset_path("assets", "icons", "icon.ico")
    if ico.is_file():
        icon.addFile(str(ico))
    for size in ICON_SIZES:
        png = asset_path("assets", "icons", f"lisan_{size}.png")
        if png.is_file():
            icon.addFile(str(png))
    if icon.isNull():
        fallback = asset_path("lisan_icon.png")
        if fallback.is_file():
            icon.addFile(str(fallback))
    return icon


def logo_pixmap(size=36, dpr=2):
    target = max(1, round(size * dpr))
    for candidate in (
        asset_path("assets", "icons", "lisan_128.png"),
        asset_path("assets", "icons", "lisan_256.png"),
        asset_path("lisan_icon.png"),
    ):
        if candidate.is_file():
            pm = QPixmap(str(candidate))
            if not pm.isNull():
                scaled = pm.scaled(
                    target, target, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                scaled.setDevicePixelRatio(dpr)
                return scaled
    return QPixmap()
