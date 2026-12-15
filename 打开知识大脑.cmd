@echo off
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -B -m workbench.studio open
if errorlevel 1 pause
