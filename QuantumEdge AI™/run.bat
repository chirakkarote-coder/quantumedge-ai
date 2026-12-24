@echo off
rem ======================================================================
rem  QuantumEdge AI - the one launcher (Windows)
rem  PAPER TRADING ONLY. LIVE EXECUTION LOCKED. Nothing here places orders.
rem
rem  Double-click this file and pick from the menu (it picks for you after
rem  15 seconds: option 2 on a weekday in market hours when .env holds a
rem  DhanHQ token, otherwise option 1):
rem    1  Start the app. In market hours with a DhanHQ token in .env it starts
rem       the recorder by itself and shows LIVE data; otherwise it shows the
rem       last recorded day (set QE_AUTO_LIVE=0 in .env to turn this off)
rem    2  Start the app with LIVE DhanHQ data: opens the recorder in a
rem       second window and the app follows it automatically
rem    3  Recorder only (no app)
rem    4  Run the tests
rem    5  Test the DhanHQ connection (downloads the instrument master)
rem
rem  Shortcuts without the menu:  run.bat app | live | record [args] | test
rem  (this replaces the old record.bat and run-tests.bat)
rem
rem  First run: finds a Python 3.12 or 3.11 (3.13+/3.14 are skipped), sets
rem  up .venv (or a portable Python in .python), installs dependencies.
rem  To force a particular Python, put QE_PYTHON=C:\path\to\python.exe in .env.
rem  The folder may contain spaces and the TM sign: every path is quoted.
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
set "MODE=%~1"
set "ARGS="
if not "%~1"=="" for /f "tokens=1,*" %%A in ("%*") do set "ARGS=%%B"

echo.
echo  QuantumEdge AI  -  PAPER TRADING ONLY
echo  Folder: %APP%
echo.
if not defined MODE call :menu
if /i "%MODE%"=="record" title QuantumEdge AI - DhanHQ recorder (market data only, no orders)
if /i "%MODE%"=="test" title QuantumEdge AI - tests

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
rem  The zip ships the official Python 3.12 (python.org's NuGet build) in runtime\python: no download needed.
if not defined BASE if exist "%APP%runtime\python\python.exe" call :tryfull "%APP%runtime\python\python.exe"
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
set "PIPWHL="
for %%W in ("%APP%wheels\pip-*.whl") do set "PIPWHL=%%~fW"
if not exist "%EMB%\Lib\site-packages\pip" if defined PIPWHL (
  echo  Installing pip into the portable Python from the bundled wheel ...
  "%EMB%\python.exe" "%PIPWHL%\pip" install --no-index --find-links "%APP%wheels" --no-warn-script-location -q pip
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
call :pipi -r "%APP%backend\requirements.txt"
if errorlevel 1 (
  echo [!] Installing dependencies failed. Check the internet connection and try again.
  goto :fail
)
"%RPY%" -c "import fastapi, starlette, uvicorn, pydantic, yaml, opentelemetry" >nul 2>&1 || (
  echo [!] The installed packages do not import. Delete the .venv and .python folders and run this again.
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

rem ---- 3. What to run ------------------------------------------------------------
if /i "%MODE%"=="record" goto :mode_record
if /i "%MODE%"=="test" goto :mode_test
if /i "%MODE%"=="live" goto :mode_live
goto :mode_app

:mode_live
call :hastoken || (
  echo [!] LIVE needs DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in .env. Starting the app without the recorder.
  echo     Add them in the app: Administration ^> DhanHQ Administration, then choose option 2 again.
  goto :mode_app
)
echo  Opening the DhanHQ recorder in a second window ...
start "QuantumEdge AI - DhanHQ recorder (no orders)" cmd /c ""%~f0" record"
set "QE_AUTOSTART=live"
echo  The app will follow the recording as soon as it starts writing.
goto :mode_app

:mode_record
call :hastoken || (
  echo  .env has no DhanHQ token. Copy .env.example to .env and fill in DHAN_CLIENT_ID and
  echo  DHAN_ACCESS_TOKEN, or save them in the app ^(Administration ^> DhanHQ Administration^).
  goto :fail
)
call :pipi -r "%APP%backend\requirements.txt"
if errorlevel 1 (
  echo [!] Could not install the recorder dependencies. Check the internet connection.
  goto :fail
)
echo.
echo  DhanHQ recorder starting. Data goes to the app's data folder ^(data\sessions, or ..\QuantumEdge-data\sessions for a zip build^)
echo  Keep this window open until 15:50 IST (F&O trades to 15:45 from 7 Dec). Ctrl+C stops early and still saves.
echo.
"%RPY%" "%APP%tools\record.py" %ARGS%
echo.
pause
goto :end

:mode_test
call :pipi -r "%APP%backend\requirements-dev.txt"
pushd "%APP%backend"
"%RPY%" -m pytest -q -p no:cacheprovider
popd
pause
goto :end

:mode_app
rem ---- Live-lock check, then start the app ------------------------------------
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
:pipi
rem  pip install the pinned versions: from the bundled wheels folder first (offline), else from PyPI.
if exist "%APP%wheels" (
  "%RPY%" -m pip install --disable-pip-version-check --no-warn-script-location -q --no-index --find-links "%APP%wheels" %*
  if not errorlevel 1 exit /b 0
  echo  Bundled wheels did not cover this Python; downloading the same pinned versions ...
)
"%RPY%" -m pip install --disable-pip-version-check --no-warn-script-location -q %*
exit /b %errorlevel%

:menu
set "DEF=1"
set "MKT=0"
for /f "usebackq delims=" %%H in (`powershell -NoProfile -Command "$d=Get-Date; if($d.DayOfWeek -ge 1 -and $d.DayOfWeek -le 5 -and $d.TimeOfDay -ge [TimeSpan]'08:30' -and $d.TimeOfDay -le [TimeSpan]'15:30'){'1'}else{'0'}" 2^>nul`) do set "MKT=%%H"
call :hastoken && if "%MKT%"=="1" set "DEF=2"
echo   1  Start the app (goes LIVE by itself in market hours when .env has a token)
echo   2  Start the app with LIVE DhanHQ data (opens the recorder too)
echo   3  Recorder only
echo   4  Run the tests
echo   5  Test the DhanHQ connection
echo.
choice /c 12345 /t 15 /d %DEF% /n /m " Choose 1-5 (option %DEF% starts in 15 seconds): "
if errorlevel 5 (set "MODE=record" & set "ARGS=fetch-master" & exit /b 0)
if errorlevel 4 (set "MODE=test" & exit /b 0)
if errorlevel 3 (set "MODE=record" & exit /b 0)
if errorlevel 2 (set "MODE=live" & exit /b 0)
set "MODE=app"
exit /b 0

:hastoken
rem  .env has a non-empty DHAN_ACCESS_TOKEN (the value itself is never printed).
rem  11 Dec 2026: findstr could not open .env under the TM-sign folder with code page 65001, so options 2
rem  and 3 said "no DhanHQ token" although the app read it fine. PowerShell gets the path through the
rem  environment (Unicode) and reads the file as UTF-8.
if not exist "%APP%.env" exit /b 1
set "QE_ENVF=%APP%.env"
powershell -NoProfile -Command "try { $t = Get-Content -LiteralPath $env:QE_ENVF -Encoding UTF8 -ErrorAction Stop | Where-Object { $_ -match '^\s*DHAN_ACCESS_TOKEN\s*=\s*\S' }; if ($t) { exit 0 } else { exit 1 } } catch { exit 2 }" >nul 2>&1
set "HT=%errorlevel%"
if "%HT%"=="0" exit /b 0
if "%HT%"=="1" exit /b 1
rem  PowerShell missing or blocked: fall back to findstr
findstr /r /b /c:"DHAN_ACCESS_TOKEN=..*" "%APP%.env" >nul 2>&1
exit /b %errorlevel%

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
