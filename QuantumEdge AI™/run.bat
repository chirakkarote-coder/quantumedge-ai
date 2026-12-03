@echo off
rem ======================================================================
rem  QuantumEdge AI - one-click launcher (Windows)
rem  PAPER TRADING ONLY. LIVE EXECUTION LOCKED.
rem
rem  Double-click this file. It:
rem    1. finds a Python 3.12 or 3.11 it can use (3.13+/3.14 are skipped)
rem       - a normal install  -> private environment in .venv
rem       - otherwise a portable "embeddable" Python in .python
rem         (copied from %LocalAppData%\Programs\PythonEmbed312 or
rem          downloaded from python.org; no installer, no admin rights)
rem    2. installs the dependencies (first run only needs internet)
rem    3. starts the platform and opens the dashboard in your browser
rem  Close this window (or press Ctrl+C) to stop.
rem
rem  To force a particular Python, put a line like this in .env:
rem    QE_PYTHON=C:\path\to\python.exe
rem
rem  The folder may contain spaces and the TM sign: every path is quoted
rem  and taken from this file's own location, never typed in.
rem ======================================================================
setlocal EnableExtensions
chcp 65001 >nul
title QuantumEdge AI - Paper Trading
cd /d "%~dp0"
set "APP=%~dp0"
set "VENV=%APP%.venv"
set "EMB=%APP%.python"
set "EMBVER=3.12.10"
set "PORT=8000"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "RPY="
set "BASE="

echo.
echo  QuantumEdge AI  -  PAPER TRADING ONLY
echo  Folder: %APP%
echo.

rem ---- 1a. Already set up? ------------------------------------------------
if exist "%VENV%\Scripts\python.exe" call :ok "%VENV%\Scripts\python.exe" && set "RPY=%VENV%\Scripts\python.exe"
if not defined RPY if exist "%EMB%\python.exe" if exist "%EMB%\Lib\site-packages\pip" call :ok "%EMB%\python.exe" && set "RPY=%EMB%\python.exe"
if defined RPY goto :deps
if exist "%VENV%" (
  echo  Removing an unusable .venv ...
  rmdir /s /q "%VENV%"
)

rem ---- 1b. A full Python 3.12/3.11 that can make a venv ---------------------
if exist "%APP%.env" for /f "usebackq tokens=1,* delims==" %%A in ("%APP%.env") do (
  if /i "%%A"=="QE_PYTHON" if not defined BASE call :tryfull "%%~B"
)
if not defined BASE for /f "usebackq delims=" %%P in (`py -3.12 -c "import sys;print(sys.executable)" 2^>nul`) do call :tryfull "%%P"
if not defined BASE for /f "usebackq delims=" %%P in (`py -3.11 -c "import sys;print(sys.executable)" 2^>nul`) do call :tryfull "%%P"
for %%D in ("%LocalAppData%\Programs\Python\Python312" "%LocalAppData%\Programs\Python\Python311" "%ProgramFiles%\Python312" "%ProgramFiles%\Python311" "C:\Python312" "C:\Python311") do (
  if not defined BASE if exist "%%~D\python.exe" call :tryfull "%%~D\python.exe"
)
if not defined BASE for /f "delims=" %%P in ('where python 2^>nul') do (
  if not defined BASE call :tryfull "%%P"
)
if not defined BASE goto :embedded

echo  Using Python: %BASE%
echo  Creating the environment in .venv ...
"%BASE%" -m venv "%VENV%"
if errorlevel 1 goto :embedded
set "RPY=%VENV%\Scripts\python.exe"
goto :deps

rem ---- 1c. Portable embeddable Python in .python (no installer) -------------
:embedded
if exist "%VENV%" rmdir /s /q "%VENV%"
echo  No installed Python 3.12/3.11 found. Setting up a portable Python in .python ...
if exist "%EMB%" rmdir /s /q "%EMB%"
set "SRC=%LocalAppData%\Programs\PythonEmbed312"
if exist "%SRC%\python.exe" (
  call :ok "%SRC%\python.exe" && (
    echo  Copying %SRC% ...
    robocopy "%SRC%" "%EMB%" /E /NFL /NDL /NJH /NJS /NP >nul
  )
)
if not exist "%EMB%\python.exe" (
  echo  Downloading Python %EMBVER% embeddable from python.org ...
  mkdir "%EMB%" 2>nul
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing 'https://www.python.org/ftp/python/%EMBVER%/python-%EMBVER%-embed-amd64.zip' -OutFile \"$env:EMB\py.zip\"; Expand-Archive -Force \"$env:EMB\py.zip\" \"$env:EMB\"; Remove-Item \"$env:EMB\py.zip\""
)
if not exist "%EMB%\python.exe" (
  echo [!] Could not set up a portable Python.
  echo     Either check the internet connection and run this again, or put
  echo     QE_PYTHON=C:\path\to\python.exe  ^(a Python 3.12 or 3.11^) in a .env file here.
  goto :fail
)
rem Rewrite the ._pth file: enable site-packages and add the backend folder.
set "ZIPNAME="
for %%Z in ("%EMB%\python3*.zip") do set "ZIPNAME=%%~nxZ"
del /q "%EMB%\python3*._pth" 2>nul
set "PTH=%EMB%\%ZIPNAME:.zip=._pth%"
> "%PTH%" (
  echo %ZIPNAME%
  echo .
  echo Lib\site-packages
  echo ..\backend
  echo import site
)
call :ok "%EMB%\python.exe" || (
  echo [!] The portable Python is not 3.12 or 3.11.
  goto :fail
)
if not exist "%EMB%\Lib\site-packages\pip" (
  echo  Installing pip into the portable Python ...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing 'https://bootstrap.pypa.io/get-pip.py' -OutFile \"$env:EMB\get-pip.py\""
  "%EMB%\python.exe" "%EMB%\get-pip.py" --no-warn-script-location -q
  del /q "%EMB%\get-pip.py" 2>nul
)
if not exist "%EMB%\Lib\site-packages\pip" (
  echo [!] pip could not be installed. Check the internet connection and run this again.
  goto :fail
)
set "RPY=%EMB%\python.exe"

rem ---- 2. Dependencies --------------------------------------------------------
:deps
echo  Python for the app: %RPY%
echo  Checking dependencies ...
"%RPY%" -m pip install --disable-pip-version-check --no-warn-script-location -q -r "%APP%backend\requirements.txt"
if errorlevel 1 (
  echo [!] Installing dependencies failed. Check the internet connection and try again.
  goto :fail
)
if exist "%APP%.env" findstr /r /c:"^ *REDIS_URL=." /c:"^ *DATABASE_URL=." "%APP%.env" >nul 2>&1 && (
  "%RPY%" -m pip install --disable-pip-version-check --no-warn-script-location -q -r "%APP%backend\requirements-optional.txt"
)

rem ---- Dashboard files (built copy ships with the app; Node.js not needed) ----
if not exist "%APP%frontend\dist\index.html" (
  where npm >nul 2>&1 && (
    echo  Building the dashboard ...
    pushd "%APP%frontend" && call npm install --no-audit --no-fund && call npm run build & popd
  )
)
if not exist "%APP%frontend\dist\index.html" echo [!] Dashboard files are missing; the API will still run at http://127.0.0.1:%PORT%/docs

rem ---- 3. Live-lock check, then start ---------------------------------------
pushd "%APP%backend"
"%RPY%" -m qe.cli lock >nul 2>&1
if errorlevel 1 (
  echo [!] The live-execution lock check failed. The platform will not start.
  "%RPY%" -m qe.cli lock
  popd
  goto :fail
)
echo  Live-execution lock: ENGAGED (paper only)
echo  Opening http://127.0.0.1:%PORT%/  ...
start "" /b cmd /c "timeout /t 4 /nobreak >nul & start "" http://127.0.0.1:%PORT%/"
"%RPY%" -m uvicorn qe.api.main:app --host 127.0.0.1 --port %PORT%
popd
goto :end

rem ---- helpers ---------------------------------------------------------------
:ok
rem  %1 runs and is Python 3.11 or 3.12
"%~1" -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)" >nul 2>&1
exit /b %errorlevel%

:tryfull
rem  %1 is Python 3.11/3.12 with venv and ensurepip (a full install, not embeddable)
if "%~1"=="" exit /b 1
if not exist "%~1" exit /b 1
"%~1" -c "import sys, venv, ensurepip; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)" >nul 2>&1
if errorlevel 1 exit /b 1
set "BASE=%~1"
exit /b 0

:fail
echo.
echo  QuantumEdge AI did not start. See the message above.
pause
exit /b 1

:end
endlocal
