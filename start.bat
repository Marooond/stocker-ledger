@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First start: setting things up. This needs the internet and happens once.
  py -3 -m venv .venv || (echo Python was not found. Install Python 3.13 from https://www.python.org/downloads/ and try again. & pause & exit /b 1)
)
if not exist .env copy .env.example .env >nul
fc /b requirements.txt .venv\installed.txt >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt || (echo The set-up failed. Check your internet connection and try again. & pause & exit /b 1)
  copy /y requirements.txt .venv\installed.txt >nul
)
.venv\Scripts\python.exe run.py
pause
