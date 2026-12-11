@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem Use the project virtualenv if it exists
if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"

echo Starting myAISky backend at http://127.0.0.1:8000
echo Press Ctrl+C to stop.
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000

pause
