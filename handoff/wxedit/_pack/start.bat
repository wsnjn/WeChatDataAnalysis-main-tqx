@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
setlocal enabledelayedexpansion

set "PWEXE="
if exist ".venv\Scripts\pythonw.exe" set "PWEXE=%CD%\.venv\Scripts\pythonw.exe"

if not defined PWEXE (
    where py >nul 2>nul
    if not errorlevel 1 (
        for /f "delims=" %%i in ('py -3 -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do (
            if exist "%%i" set "PWEXE=%%i"
        )
    )
)
if not defined PWEXE (
    where pythonw >nul 2>nul
    if not errorlevel 1 (
        for /f "delims=" %%i in ('where pythonw') do set "PWEXE=%%i"
    )
)
if not defined PWEXE (
    for %%d in (
        "%LocalAppData%\Programs\Python\Python314\pythonw.exe"
        "%LocalAppData%\Programs\Python\Python313\pythonw.exe"
        "%LocalAppData%\Programs\Python\Python312\pythonw.exe"
        "%LocalAppData%\Programs\Python\Python311\pythonw.exe"
        "%LocalAppData%\Programs\Python\Python310\pythonw.exe"
        "C:\Python312\pythonw.exe"
        "C:\Python311\pythonw.exe"
        "C:\Python310\pythonw.exe"
    ) do (
        if not defined PWEXE if exist %%d set "PWEXE=%%~d"
    )
)

if not defined PWEXE (
    echo [X] Python not found. Run "setup.bat" first.
    pause
    exit /b 1
)

start "" "!PWEXE!" "server.py"
exit