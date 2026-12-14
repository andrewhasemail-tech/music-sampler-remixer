@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo The app is not set up yet. See README.md.
    pause
    exit /b 1
)
call ".venv\Scripts\activate.bat"
start "" pythonw -m app.main %*
