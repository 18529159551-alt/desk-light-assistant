@echo off
setlocal
set "LIGHT_ROOT=%~dp0..\work"
if not exist "%LIGHT_ROOT%\light-ble-venv\Scripts\pythonw.exe" goto missing
if not exist "%LIGHT_ROOT%\jjz-ble-authorization.dpapi" goto missing
start "" "%LIGHT_ROOT%\light-ble-venv\Scripts\pythonw.exe" "%LIGHT_ROOT%\jjz_light_panel.py"
exit /b 0

:missing
echo The local JJZ Bluetooth controller or its authorization is missing.
pause
exit /b 1
