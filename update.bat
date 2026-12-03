@echo off
cd /d "%~dp0"
if "%~1"=="" (
    echo Drag an Anger Management update .zip onto this file,
    echo or use App tab ^> "Install update from file..." inside the app.
    pause
    exit /b 1
)
taskkill /f /fi "WINDOWTITLE eq Anger Management*" >nul 2>&1
".venv\Scripts\python.exe" updater.py "%~1"
if errorlevel 1 ( pause & exit /b 1 )
echo.
echo Starting the updated app...
call run.bat
timeout /t 3 >nul
