@echo off
setlocal
set "LIGHT_ROOT=%~dp0..\work"
if not exist "%LIGHT_ROOT%\light-ble-venv\Scripts\pythonw.exe" goto missing
start "" "%LIGHT_ROOT%\light-ble-venv\Scripts\pythonw.exe" "%LIGHT_ROOT%\launch_desk_light.py" %*
exit /b 0

:missing
echo The local Python environment is missing.
pause
exit /b 1
