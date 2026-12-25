@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Missing .venv. See README.md for installation.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py %*
