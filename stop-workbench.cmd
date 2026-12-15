@echo off
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -B workbench.py stop
if errorlevel 1 pause
