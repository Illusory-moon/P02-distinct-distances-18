@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ASCII only on purpose: cmd reads .bat as GBK and Chinese would be garbled.
set "PYW="
for %%P in (pythonw.exe) do if not "%%~$PATH:P"=="" set "PYW=%%~$PATH:P"
if defined PYW goto :windowless
for %%P in (python.exe) do if not "%%~$PATH:P"=="" goto :console
echo [ERROR] Python not found on PATH. Install Python 3.12 and try again.
pause
exit /b 1

:windowless
echo Starting GUI with %PYW% (no console window).
start "" "%PYW%" "%~dp0gui.py"
exit /b 0

:console
echo pythonw.exe not found; running with python.exe so errors stay visible.
python.exe "%~dp0gui.py"
echo.
echo GUI exited with code %errorlevel%.
pause
exit /b 0
