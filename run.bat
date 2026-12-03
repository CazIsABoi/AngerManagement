@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto deps

echo ============================================
echo  Anger Management - first-time setup
echo ============================================
set "PY="
for %%V in (3.12 3.13 3.11) do (
    if not defined PY ( py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V" )
)
if not defined PY ( python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1 && set "PY=python" )
if not defined PY (
    echo Python 3.12 is needed. Installing it with winget...
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
    if errorlevel 1 (
        echo.
        echo Couldn't install Python automatically. Get it from https://www.python.org/downloads/
        pause
        exit /b 1
    )
    set "PY=py -3.12"
)
echo Creating environment with %PY% ...
%PY% -m venv .venv || ( echo Failed to create the environment. & pause & exit /b 1 )

:deps
rem Install/refresh packages whenever requirements.txt changes (e.g. after an update).
fc /b requirements.txt ".venv\requirements.installed" >nul 2>&1
if errorlevel 1 (
    echo Installing packages...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || ( echo Package install failed. & pause & exit /b 1 )
    copy /y requirements.txt ".venv\requirements.installed" >nul
)
rem Speech packages are only installed if slur recognition was turned on before.
if exist ".venv\speech.enabled" (
    fc /b requirements-speech.txt ".venv\speech.installed" >nul 2>&1
    if errorlevel 1 (
        ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements-speech.txt && copy /y requirements-speech.txt ".venv\speech.installed" >nul
    )
)
start "" ".venv\Scripts\pythonw.exe" app.py %*
