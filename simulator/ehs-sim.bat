@echo off
rem EasyHotSpot Lab - command line (see README.md). Examples:
rem   ehs-sim interfaces
rem   ehs-sim doctor --iface 3
rem   ehs-sim run market-day --iface 3 --api http://192.168.1.10 --token YOUR-LAB-TOKEN
setlocal
chcp 65001 >nul
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
set "PYTHONUTF8=1"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -m ehs_sim %*
) else (
  python -m ehs_sim %*
)
