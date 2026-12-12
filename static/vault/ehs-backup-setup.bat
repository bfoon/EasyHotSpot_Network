@echo off
rem ---------------------------------------------------------------------------
rem  EasyHotSpot backup client - setup for Windows
rem
rem    ehs-backup-setup.bat [BOX-ADDRESS] [TOKEN]
rem
rem  Without them it asks. It finds Python 3.8 or newer and installs Python
rem  when it is missing (with winget, or the official installer from
rem  python.org), puts the backup client in "%LOCALAPPDATA%\EasyHotSpot Backup",
rem  connects it to the box, makes Windows run it every 15 minutes, and starts
rem  the first backup.  Run it again at any time: it updates the client.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions
title EasyHotSpot backup setup
set "DBL="
echo "%cmdcmdline%" | findstr /i /c:"%~nx0" >nul 2>&1 && set "DBL=1"
set "DIR=%LOCALAPPDATA%\EasyHotSpot Backup"
set "BOX=%~1"
set "TOKEN=%~2"
set "EMB="
if "%BOX%"=="" set "BOX=__BOX__"
if "%BOX:~0,2%"=="__" set "BOX="
if not "%TOKEN%"=="" goto :token_given
set "TOKEN=__TOKEN__"
set "EMB=1"
if "%TOKEN:~0,2%"=="__" (set "TOKEN=" & set "EMB=")
:token_given

echo.
echo   EasyHotSpot backup client - setup
echo   ---------------------------------
echo.
:ask_box
if not "%BOX%"=="" goto :have_box
set /p "BOX=Address of the EasyHotSpot box (for example http://192.168.1.1): "
goto :ask_box
:have_box
if /i not "%BOX:~0,4%"=="http" set "BOX=http://%BOX%"
if "%BOX:~-1%"=="/" set "BOX=%BOX:~0,-1%"
:ask_token
if not "%TOKEN%"=="" goto :have_token
echo The token is on the box: Backup ^& recovery ^> Computers ^& servers ^> this computer.
set /p "TOKEN=Paste this computer's token: "
goto :ask_token
:have_token

echo [1/4] Looking for Python 3.8 or newer ...
call :findpy
if defined PY goto :have_py
echo       Python is not installed - installing it now.
call :installpy
call :findpy
if defined PY goto :have_py
echo.
echo Python could not be installed automatically. Install it from
echo https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this again.
goto :fail
:have_py
echo       Using %PY% %PYA%

echo [2/4] Fetching the backup client from %BOX% ...
if not exist "%DIR%" mkdir "%DIR%"
call :fetch "%BOX%/api/v1/vault/client/ehs-backup.py" "%DIR%\ehs-backup.py.new"
call :isclient "%DIR%\ehs-backup.py.new"
if not exist "%DIR%\ehs-backup.py.new" call :fetch "%BOX%/static/vault/ehs-backup.py" "%DIR%\ehs-backup.py.new"
call :isclient "%DIR%\ehs-backup.py.new"
if exist "%DIR%\ehs-backup.py.new" goto :have_client
echo       The box does not answer at %BOX% - check the address, and that this
echo       computer is on the box's network.
goto :fail
:have_client
move /y "%DIR%\ehs-backup.py.new" "%DIR%\ehs-backup.py" >nul

echo [3/4] Connecting this computer to the box ...
"%PY%" %PYA% "%DIR%\ehs-backup.py" setup "%BOX%" "%TOKEN%"
if errorlevel 1 goto :fail
"%PY%" %PYA% "%DIR%\ehs-backup.py" install
if errorlevel 1 goto :fail

echo [4/4] First backup ...
"%PY%" %PYA% "%DIR%\ehs-backup.py" run --force
echo.
echo Done. The client is in "%DIR%".
echo Windows runs it every 15 minutes; it backs up whenever the box says it is time.
echo Choose what to back up on the box: Backup ^& recovery ^> Computers ^& servers.
echo.
if defined DBL pause
if not defined EMB exit /b 0
rem This copy holds the token: it removes itself.
(goto) 2>nul & del "%~f0"

:fail
echo.
echo Setup did not finish - see the message above.
echo.
if defined DBL pause
exit /b 1

rem ---------------------------------------------------------------- helpers
:findpy
set "PY="
set "PYA="
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do call :trypy "%%~D\python.exe"
call :trypy "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" -3
call :trypy "%SystemRoot%\py.exe" -3
for /f "delims=" %%P in ('where python 2^>nul') do call :trypath "%%P"
exit /b 0

:trypath
rem the "python" in WindowsApps is only a shortcut to the Microsoft Store
echo "%~1" | findstr /i /c:"WindowsApps" >nul 2>&1 && exit /b 0
call :trypy "%~1"
exit /b 0

:trypy
if defined PY exit /b 0
if not exist "%~1" exit /b 0
"%~1" %~2 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%~1"
set "PYA=%~2"
exit /b 0

:installpy
where winget >nul 2>&1
if errorlevel 1 goto :installpy_web
echo       Installing Python 3.12 with winget ...
winget install --exact --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
call :findpy
if defined PY exit /b 0
:installpy_web
set "PYF=python-3.12.10-amd64.exe"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PYF=python-3.12.10-arm64.exe"
if /i "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "PYF=python-3.12.10.exe"
echo       Downloading Python 3.12 from python.org ...
call :fetch "https://www.python.org/ftp/python/3.12.10/%PYF%" "%TEMP%\%PYF%"
if exist "%TEMP%\%PYF%" goto :installpy_run
echo       The download failed: this computer needs the internet once, to fetch Python.
exit /b 1
:installpy_run
echo       Installing Python - a minute or two ...
"%TEMP%\%PYF%" /quiet InstallAllUsers=0 InstallLauncherAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
del "%TEMP%\%PYF%" >nul 2>&1
exit /b 0

:fetch
del "%~2" >nul 2>&1
where curl.exe >nul 2>&1
if errorlevel 1 goto :fetch_ps
curl.exe -fsSL --retry 2 -o "%~2" "%~1"
if errorlevel 1 del "%~2" >nul 2>&1
exit /b 0
:fetch_ps
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; try { Invoke-WebRequest -UseBasicParsing -Uri '%~1' -OutFile '%~2' } catch { exit 1 }"
if errorlevel 1 del "%~2" >nul 2>&1
exit /b 0

:isclient
rem a login page or an error page is not the client
if not exist "%~1" exit /b 0
findstr /c:"EasyHotSpot backup client" "%~1" >nul 2>&1 || del "%~1" >nul 2>&1
exit /b 0
