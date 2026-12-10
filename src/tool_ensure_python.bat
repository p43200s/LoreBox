@echo off
chcp 65001 >nul
REM Ensure bin\python exists (called by start.bat and play.bat).
REM If missing or broken, download the official embeddable Python from python.org into bin\python.
REM Everything stays inside the game folder: no registry, no PATH changes, no system install.
REM On failure the previous state is kept and no partial files are left.
REM Sets PY_DIR, LB_NAME, LB_VER, LB_TITLE (read from src\app.json); returns 0 on success, 1 on failure.
REM Tests may set LOREBOX_PY_URL to override the download URL.
REM Do not use the exclamation mark anywhere: with delayed expansion enabled cmd removes it.
REM Batch files must be CRLF, UTF-8 without BOM; keep REM lines ASCII-only.

for %%I in ("%~dp0..") do set "LB_ROOT=%%~fI"
set "PY_DIR=%LB_ROOT%\bin\python"
call :APPINFO
if exist "%PY_DIR%\python.exe" (
    "%PY_DIR%\python.exe" -I -c "import sys, json, zipfile, http.server, urllib.request; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 exit /b 0
    echo bin\python 無法使用，重新建置。
)

set "LB_PY_VER=3.12.8"
if not defined LOREBOX_PY_URL set "LOREBOX_PY_URL=https://www.python.org/ftp/python/%LB_PY_VER%/python-%LB_PY_VER%-embed-amd64.zip"
if exist "%PY_DIR%.new" rmdir /s /q "%PY_DIR%.new"
if exist "%PY_DIR%.old" rmdir /s /q "%PY_DIR%.old"
if not exist "%LB_ROOT%\bin" mkdir "%LB_ROOT%\bin"
set "LB_ZIP=%LB_ROOT%\bin\python-embed.zip"

echo.
echo %LB_TITLE%：下載 Python 執行環境（官方 embeddable Python %LB_PY_VER%，約 11 MB）
echo   來源：%LOREBOX_PY_URL%
echo   安裝到：%PY_DIR%（只放在遊戲資料夾裡，不會安裝到系統）
where curl >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri '%LOREBOX_PY_URL%' -OutFile '%LB_ZIP%.part'"
) else (
    curl -L -f --progress-bar "%LOREBOX_PY_URL%" -o "%LB_ZIP%.part"
)
if errorlevel 1 goto FAIL
move /y "%LB_ZIP%.part" "%LB_ZIP%" >nul
mkdir "%PY_DIR%.new"
REM Use the Windows tar (Git's GNU tar treats C: as a remote host); fall back to PowerShell.
if exist "%SystemRoot%\System32\tar.exe" (
    "%SystemRoot%\System32\tar.exe" -xf "%LB_ZIP%" -C "%PY_DIR%.new"
) else (
    powershell -NoProfile -Command "Expand-Archive -LiteralPath '%LB_ZIP%' -DestinationPath '%PY_DIR%.new' -Force"
)
if errorlevel 1 goto FAIL
del "%LB_ZIP%" >nul 2>&1
if not exist "%PY_DIR%.new\python.exe" goto FAIL
REM python3xx._pth: stdlib only (no site, no user site-packages); the program adds src to sys.path itself.
for %%F in ("%PY_DIR%.new\python3*._pth") do (
    > "%%F" echo %%~nF.zip
    >> "%%F" echo .
)
"%PY_DIR%.new\python.exe" -I -c "import json, ctypes, zipfile, http.server, urllib.request" >nul 2>&1
if errorlevel 1 goto FAIL
if exist "%PY_DIR%" move "%PY_DIR%" "%PY_DIR%.old" >nul
move "%PY_DIR%.new" "%PY_DIR%" >nul
if errorlevel 1 goto FAIL
if exist "%PY_DIR%.old" rmdir /s /q "%PY_DIR%.old"
echo Python 執行環境就緒。
exit /b 0

:FAIL
echo [錯誤] 下載或安裝 Python 執行環境失敗，請確認網路連線與磁碟空間後再執行一次。
if exist "%PY_DIR%.new" rmdir /s /q "%PY_DIR%.new"
if exist "%PY_DIR%.old" if not exist "%PY_DIR%" move "%PY_DIR%.old" "%PY_DIR%" >nul
if exist "%LB_ZIP%" del "%LB_ZIP%" >nul 2>&1
if exist "%LB_ZIP%.part" del "%LB_ZIP%.part" >nul 2>&1
exit /b 1

:APPINFO
REM The game name and version come only from src\app.json (one key per line).
set "LB_NAME="
set "LB_VER="
for /f usebackq^ tokens^=2^,4^ delims^=^" %%A in ("%LB_ROOT%\src\app.json") do (
    if "%%A"=="name" set "LB_NAME=%%B"
    if "%%A"=="version" set "LB_VER=%%B"
)
set "LB_TITLE=%LB_NAME% V%LB_VER%"
exit /b 0
