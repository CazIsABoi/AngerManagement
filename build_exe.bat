@echo off
rem Builds dist\AngerManagement-v<version>-windows.zip (the .exe package)
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\build_exe.py
pause
