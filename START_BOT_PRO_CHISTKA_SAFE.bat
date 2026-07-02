@echo off
setlocal EnableExtensions
title PRO-CHISTKA Bot Launcher
cd /d "%~dp0"

echo ================================================
echo   PRO-CHISTKA Telegram Bot v07 - safe launcher
echo ================================================
echo.

if not exist "requirements.txt" (
    echo ERROR: requirements.txt not found.
    echo Put this .bat file into the main pro_chistka_bot folder.
    echo It must be near requirements.txt, .env, catalog.json and app folder.
    echo.
    pause
    exit /b 1
)

if not exist ".env" (
    echo File .env not found.
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo Created .env from .env.example.
        echo Notepad will open now. Fill TELEGRAM_BOT_TOKEN, MANAGER_CHAT_ID, MANAGER_THREAD_ID.
        echo Save the file, close Notepad, then run this launcher again.
        echo.
        notepad ".env"
    ) else (
        echo Create .env manually with bot settings.
    )
    echo.
    pause
    exit /b 1
)

set "PY_CMD="
where py >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3"

if not defined PY_CMD (
    where python >nul 2>nul
    if not errorlevel 1 set "PY_CMD=python"
)

if not defined PY_CMD (
    echo ERROR: Python not found.
    echo Install Python 3.12 and enable: Add python.exe to PATH.
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo ERROR: cannot create .venv.
        pause
        exit /b 1
    )
)

echo.
echo Installing/checking dependencies...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo ERROR: cannot install dependencies.
    echo Check internet connection and requirements.txt.
    pause
    exit /b 1
)

echo.
echo Starting bot and admin panel...
echo Admin panel: http://127.0.0.1:8000
echo To stop bot press Ctrl+C or close this window.
echo.
".venv\Scripts\python.exe" -m app.main

echo.
echo Bot stopped.
pause
