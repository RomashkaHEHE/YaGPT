@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" studio.py --open
if errorlevel 1 pause
