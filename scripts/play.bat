@echo off
rem Plays the recompiled game with the native Windows runner.
rem usage: scripts\play.bat [extra ps2run options]
setlocal
set "ROOT=%~dp0.."
set "GAME=%GAME%"
if "%GAME%"=="" set "GAME=nxc"
if not exist "%ROOT%\build\native-%GAME%\ps2run.exe" (
  echo No build in build\native-%GAME%. Run scripts\port-windows.cmd first.
  exit /b 1
)
pushd "%ROOT%"
"build\native-%GAME%\ps2run.exe" "games\%GAME%\disc\SLPS_255.05" --disc "games\%GAME%\disc.iso" --memcard "games\%GAME%\card.ps2" --window %*
popd
