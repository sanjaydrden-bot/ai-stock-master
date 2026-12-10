@echo off
REM Server ko chupke se (minimized) chalata hai. Windows start hone par apne aap chalta hai.
cd /d "%~dp0"
start "AI Stock Master server" /min ".venv\Scripts\python.exe" -m uvicorn app.server:app --host 127.0.0.1 --port 8000
