@echo off
rem Runs scripts/port.sh from the MSYS2 CLANG64 environment on Windows.
rem usage: scripts\port-windows.cmd <name> <game.chd|game.iso> [port.sh options]
setlocal
for %%i in ("%~dp0..") do set "ROOT=%%~fi"
set "MSYS="
for %%d in ("%~dp0..\tools\msys64" "%~dp0..\..\tools\msys64" "C:\msys64") do (
  if exist "%%~d\usr\bin\bash.exe" if not defined MSYS set "MSYS=%%~d"
)
if not defined MSYS (
  echo MSYS2 was not found. Install it, or extract a portable one into tools\msys64.
  exit /b 1
)
set "MSYSTEM=CLANG64"
set "UROOT=%ROOT:\=/%"
"%MSYS%\usr\bin\bash.exe" -lc "cd '%UROOT%' && scripts/port.sh %*"
exit /b %ERRORLEVEL%