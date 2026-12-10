@echo off
echo Gemini API key clipboard se .env mein save ho rahi hai...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\save_key.ps1" GEMINI_API_KEY
pause
