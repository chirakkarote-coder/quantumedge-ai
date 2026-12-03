@echo off
rem ======================================================================
rem  QuantumEdge AI - one-click launcher (Windows)
rem  PAPER TRADING ONLY. LIVE EXECUTION LOCKED.
rem
rem  Double-click this file. It:
rem    1. finds Python 3.12 or 3.11 (3.13+/3.14 are skipped on purpose)
rem    2. creates a private environment in .venv next to this file
rem    3. installs the dependencies (first run only needs internet)
rem    4. starts the platform and opens the dashboard in your browser
rem  Close this window (or press Ctrl+C) to stop.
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
set "PORT=8000"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo  QuantumEdge AI  -  PAPER TRADING ONLY
echo  Folder: %APP%
echo.

rem ---- 1. Python 3.12 or 3.11 ------------------------------------------
set "PY="
py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12"
if not defined PY py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY="%LocalAppData%\Programs\Python\Python312\python.exe""
if not defined PY if exist "%LocalAppData%\Programs\Python\Python311\python.exe" set "PY="%LocalAppData%\Programs\Python\Python311\python.exe""
if not defined PY if exist "%ProgramFiles%\Python312\python.exe" set "PY="%ProgramFiles%\Python312\python.exe""
if not defined PY if exist "%ProgramFiles%\Python311\python.exe" set "PY="%ProgramFiles%\Python311\python.exe""
if not defined PY (
  echo [!] Python 3.12 or 3.11 was not found.
  echo     Newer versions such as 3.14 are not used, because some packages do not support them yet.
  echo     Install Python 3.12 from https://www.python.org/downloads/windows/
  echo     or run:  winget install Python.Python.3.12
  echo     Then double-click run.bat again.
  goto :fail
)
echo  Using Python: %PY%

rem ---- 2. Private environment ---------------------------------------------
if exist "%VENV%\Scripts\python.exe" (
  "%VENV%\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)" >nul 2>&1
  if errorlevel 1 (
    echo  The existing .venv uses an unsupported Python. Rebuilding it...
    rmdir /s /q "%VENV%"
  )
)
if not exist "%VENV%\Scripts\python.exe" (
  echo  Creating the environment in .venv ...
  %PY% -m venv "%VENV%"
  if errorlevel 1 goto :fail
)

rem ---- 3. Dependencies --------------------------------------------------------
echo  Checking dependencies ...
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "%APP%backend\requirements.txt"
if errorlevel 1 (
  echo [!] Installing dependencies failed. Check the internet connection and try again.
  goto :fail
)
if exist "%APP%.env" findstr /r /c:"^ *REDIS_URL=." /c:"^ *DATABASE_URL=." "%APP%.env" >nul 2>&1 && (
  "%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "%APP%backend\requirements-optional.txt"
)

rem ---- Dashboard files (built copy ships with the app; Node.js not needed) ----
if not exist "%APP%frontend\dist\index.html" (
  where npm >nul 2>&1 && (
    echo  Building the dashboard ...
    pushd "%APP%frontend" && call npm install --no-audit --no-fund && call npm run build & popd
  )
)
if not exist "%APP%frontend\dist\index.html" echo [!] Dashboard files are missing; the API will still run at http://127.0.0.1:%PORT%/docs

rem ---- 4. Live-lock check, then start ---------------------------------------
pushd "%APP%backend"
"%VENV%\Scripts\python.exe" -m qe.cli lock >nul 2>&1
if errorlevel 1 (
  echo [!] The live-execution lock check failed. The platform will not start.
  "%VENV%\Scripts\python.exe" -m qe.cli lock
  popd
  goto :fail
)
echo  Live-execution lock: ENGAGED (paper only)
echo  Opening http://127.0.0.1:%PORT%/  ...
start "" /b cmd /c "timeout /t 4 /nobreak >nul & start "" http://127.0.0.1:%PORT%/"
"%VENV%\Scripts\python.exe" -m uvicorn qe.api.main:app --host 127.0.0.1 --port %PORT%
popd
goto :end

:fail
echo.
echo  QuantumEdge AI did not start. See the message above.
pause
exit /b 1

:end
endlocal
