@echo off
REM Windows Startup folder mein AI Stock Master ka launcher daalta hai.
set "SU=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%SU%\AI Stock Master.bat" echo @echo off
>> "%SU%\AI Stock Master.bat" echo call "%~dp0server_autostart.bat"
if exist "%SU%\AI Stock Master.bat" (echo Auto-start set ho gaya. Ab computer on hote hi server chalega.) else (echo Kuch gadbad hui, auto-start set nahi hua.)
pause
