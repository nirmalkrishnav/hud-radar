@echo off
REM ============================================================
REM  HUD Radar launcher
REM  Double-click to start. Creates a venv on first run.
REM ============================================================
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [setup] Creating virtual environment...
    py -3 -m venv .venv || python -m venv .venv
    call ".venv\Scripts\activate.bat"
    echo [setup] Installing dependencies...
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
) else (
    call ".venv\Scripts\activate.bat"
)

REM Run without a console window flashing: use pythonw
start "" ".venv\Scripts\pythonw.exe" hud_radar.py
endlocal
