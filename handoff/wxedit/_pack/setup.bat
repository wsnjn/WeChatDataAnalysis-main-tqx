@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal enabledelayedexpansion

echo ==========================================
echo   WeChat DB Editor - First Time Setup
echo ==========================================
echo.

set "PYEXE="
if exist ".venv\Scripts\python.exe" set "PYEXE=%CD%\.venv\Scripts\python.exe"

if not defined PYEXE (
    where py >nul 2>nul
    if not errorlevel 1 (
        for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
    )
)
if not defined PYEXE (
    where python >nul 2>nul
    if not errorlevel 1 (
        for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
    )
)
if not defined PYEXE (
    for %%d in (
        "%LocalAppData%\Programs\Python\Python314\python.exe"
        "%LocalAppData%\Programs\Python\Python313\python.exe"
        "%LocalAppData%\Programs\Python\Python312\python.exe"
        "%LocalAppData%\Programs\Python\Python311\python.exe"
        "%LocalAppData%\Programs\Python\Python310\python.exe"
        "C:\Python312\python.exe"
        "C:\Python311\python.exe"
        "C:\Python310\python.exe"
    ) do (
        if not defined PYEXE if exist %%d set "PYEXE=%%~d"
    )
)

if not defined PYEXE (
    echo [X] Python 3.10+ not found.
    echo     1. Download from https://www.python.org/downloads/
    echo     2. During install, CHECK "Add python.exe to PATH"
    echo     3. Then run this file again
    pause
    exit /b 1
)
echo Using Python: !PYEXE!

echo.
echo [1/3] Creating venv .venv ...
if not exist ".venv\Scripts\python.exe" (
    "!PYEXE!" -m venv .venv
    if errorlevel 1 (
        echo [X] Failed to create venv
        pause
        exit /b 1
    )
) else (
    echo      exists, skip
)

echo.
echo [2/3] Installing dependencies (needs internet, ~30MB) ...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [X] pip install failed - check your network
    pause
    exit /b 1
)

echo.
echo [3/3] Self check ...
".venv\Scripts\python.exe" -c "import Crypto, zstandard, PIL, openpyxl, psutil; print('   all dependencies OK')"
if errorlevel 1 (
    echo [X] self check failed
    pause
    exit /b 1
)

echo.
echo ==========================================
echo   Done. Double click "start.bat" to run.
echo ==========================================
pause