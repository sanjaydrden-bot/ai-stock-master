@echo off
echo Upstox Analytics token clipboard se .env mein save ho raha hai...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\save_key.ps1" UPSTOX_ANALYTICS_TOKEN
pause
