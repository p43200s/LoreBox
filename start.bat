@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
REM Web version (main entry).
REM 1. Make sure bin\python exists; download it automatically if needed (src\tool_ensure_python.bat).
REM 2. Start the program; the main menu guides the player to install llama.cpp and a model.
REM Everything stays inside the game folder (bin, data, _logs, _cache).
call "%~dp0src\tool_ensure_python.bat"
if errorlevel 1 (
    pause
    exit /b 1
)
title %LB_TITLE%
REM -I: isolated mode (ignore PYTHON* variables and user site-packages); -B: no .pyc files.
REM Normally runs pythonw in the background (output in _logs\app.log); "start.bat debug" shows a console.
if /i "%~1"=="debug" (
    "%PY_DIR%\python.exe" -I -B "%~dp0src\app.py" %2 %3 %4
    pause
) else (
    start "" "%PY_DIR%\pythonw.exe" -I -B "%~dp0src\app.py" %*
)
