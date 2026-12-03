@echo off
rem Usage: release.bat [new version, e.g. 1.2.0]   (default: bump the last number)
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\release.py %*
pause
