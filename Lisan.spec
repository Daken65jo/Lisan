# -*- mode: python ; coding: utf-8 -*-
"""Lean PyInstaller build spec for Lisan (Windows 11 portable release)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    VSVersionInfo,
    FixedFileInfo,
    StringFileInfo,
    StringTable,
    StringStruct,
    VarFileInfo,
    VarStruct,
)

ROOT = Path(SPECPATH)

rapidocr_datas = [
    (src, dst)
    for src, dst in collect_data_files("rapidocr_onnxruntime")
    if Path(src).suffix.lower() in (".yaml", ".yml", ".onnx")
]

icon_datas = [
    (str(p), "assets/icons")
    for p in sorted((ROOT / "assets" / "icons").iterdir())
    if p.is_file()
]

hiddenimports = [
    "winrt.runtime",
    "winrt.windows.globalization",
    "winrt.windows.graphics.imaging",
    "winrt.windows.storage.streams",
    "winrt.windows.media.ocr",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "win32api",
    "win32con",
    "win32crypt",
    "win32event",
    "win32gui",
    "win32process",
    "win32com.shell.shell",
    "win32com.shell.shellcon",
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "rapidocr_onnxruntime",
    "onnxruntime",
    "pyclipper",
    "shapely",
    "yaml",
    "PIL.Image",
    "chat_window",
    "gaming_chat",
    "winmm_recorder",
    "vision",
    "translate",
    "resources",
] + collect_submodules("rapidocr_onnxruntime")

excludes = [
    # Unused heavy Qt6 modules
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtConcurrent",
    "PySide6.QtDataVisualization",
    "PySide6.QtDBus",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtHttpServer",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNetworkAuth",
    "PySide6.QtNfc",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtPrintSupport",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtShaderTools",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "PySide6.QtWebView",
    "PySide6.QtXml",
    # Unused third-party / stdlib dev & test packages
    "tkinter",
    "unittest",
    "pytest",
    "pydoc",
    "doctest",
    "deep_translator",
    "bs4",
    "soupsieve",
    "tqdm",
    "colorama",
    "google",
    "protobuf",
    "pythonwin",
    "setuptools",
    "pkg_resources",
    "pip",
    "test_chat",
    "test_gemini",
    "test_hotkeys",
    "test_startup",
    "test_updates",
    "test_valorant",
    "selftest",
    "integration_test",
]

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=[],
    datas=icon_datas + rapidocr_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# Trim unneeded binaries and data files to keep the portable bundle lean.
DROP_BINARY_SUBSTRINGS = (
    ".pdb",
    "opengl32sw.dll",
    "d3dcompiler_47.dll",
    "opencv_videoio_ffmpeg",
    "qt6pdf",
    "qt6qml",
    "qt6quick",
    "qt6opengl",
    "qt6svg",
    "qt6virtualkeyboard",
    "qt6shadertools",
    "qt6multimedia",
    "qt6web",
    "qt6sql",
    "qt6printsupport",
    "qt63d",
    "pyside6\\plugins\\generic\\",
    "pyside6\\plugins\\iconengines\\",
    "pyside6\\plugins\\networkinformation\\",
    "pyside6\\plugins\\platforminputcontexts\\",
    "pyside6\\plugins\\tls\\",
    "pyside6\\plugins\\imageformats\\qgif",
    "pyside6\\plugins\\imageformats\\qicns",
    "pyside6\\plugins\\imageformats\\qjpeg",
    "pyside6\\plugins\\imageformats\\qpdf",
    "pyside6\\plugins\\imageformats\\qsvg",
    "pyside6\\plugins\\imageformats\\qtga",
    "pyside6\\plugins\\imageformats\\qtiff",
    "pyside6\\plugins\\imageformats\\qwbmp",
    "pyside6\\plugins\\imageformats\\qwebp",
    "pyside6\\plugins\\platforms\\qdirect2d",
    "pyside6\\plugins\\platforms\\qminimal",
    "pyside6\\plugins\\platforms\\qoffscreen",
    "onnxruntime\\capi\\onnxruntime.dll",
    "pil\\_avif",
    "pil\\_imagingft",
    "pil\\_webp",
    "pil\\_imagingcms",
    "pil\\_imagingtk",
)

DROP_DATA_SUBSTRINGS = (
    ".pdb",
    ".pyi",
    "pyside6\\translations\\",
    "pyside6\\qml\\",
    "pyside6\\typesystems\\",
    "pyside6\\include\\",
)


def keep_entry(dest_path, drop_list):
    norm = dest_path.replace("/", "\\").lower()
    return not any(token in norm for token in drop_list)


a.binaries = [b for b in a.binaries if keep_entry(b[0], DROP_BINARY_SUBSTRINGS)]
a.datas = [d for d in a.datas if keep_entry(d[0], DROP_DATA_SUBSTRINGS)]

pyz = PYZ(a.pure)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=(1, 0, 0, 0),
        prodvers=(1, 0, 0, 0),
        mask=0x3F,
        flags=0x0,
        OS=0x40004,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", "Daken65jo"),
                        StringStruct(
                            "FileDescription", "Lisan - Arabic Game Translator"
                        ),
                        StringStruct("FileVersion", "1.0.0.0"),
                        StringStruct("InternalName", "Lisan"),
                        StringStruct("LegalCopyright", "MIT License"),
                        StringStruct("OriginalFilename", "Lisan.exe"),
                        StringStruct("ProductName", "Lisan"),
                        StringStruct("ProductVersion", "1.0.0"),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Lisan",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "icons" / "icon.ico"),
    version=version_info,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Lisan",
)
