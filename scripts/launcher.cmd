@echo off
rem Starts scripts\launcher.py without a console window when Python 3 is present.
setlocal
set "HERE=%~dp0"
where pythonw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pythonw.exe "%HERE%launcher.py"
  exit /b 0
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pyw.exe -3 "%HERE%launcher.py"
  exit /b 0
)
where python.exe >nul 2>&1
if not errorlevel 1 (
  python.exe "%HERE%launcher.py"
  exit /b %ERRORLEVEL%
)
echo Python 3 with tkinter is required to run the launcher.
pause
exit /b 1