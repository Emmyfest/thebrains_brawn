@echo off
cd /d "%~dp0"
if not exist .venv (
  echo Run setup.bat first.
  exit /b 1
)
.venv\Scripts\python app.py
