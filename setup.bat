@echo off
cd /d "%~dp0"
echo AI Stock Master setup shuru...
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if not exist .env copy .env.example .env
echo.
echo Setup ho gaya. Ab .env file kholkar Upstox aur Gemini keys daalein.
pause
