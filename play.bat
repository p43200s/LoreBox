@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
REM Terminal version. Downloads bin\python on first run (src\tool_ensure_python.bat).
call "%~dp0src\tool_ensure_python.bat"
if errorlevel 1 (
    pause
    exit /b 1
)
title %LB_TITLE%
"%PY_DIR%\python.exe" -I -B "%~dp0src\main.py" %*
if errorlevel 1 pause
