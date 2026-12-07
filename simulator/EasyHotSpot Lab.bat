@echo off
rem Double-click to start EasyHotSpot Lab on Windows.
title EasyHotSpot Lab
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
set "PYTHONUTF8=1"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
  echo.
  echo   Python 3.11 or newer is needed: https://www.python.org/downloads/windows/
  echo   Tick "Add python.exe to PATH" when installing, then double-click this file again.
  echo.
  pause
  exit /b 1
)
if not exist "%SystemRoot%\System32\Npcap\wpcap.dll" (
  echo.
  echo   Npcap is needed - the free packet driver that lets the lab send as many devices:
  echo   https://npcap.com/#download  ^(keep "WinPcap API-compatible mode" ticked^)
  echo.
  start "" "https://npcap.com/#download"
  pause
  exit /b 1
)
%PY% -m ehs_sim wizard %*
echo.
pause
