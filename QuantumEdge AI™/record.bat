@echo off
rem ======================================================================
rem  QuantumEdge AI - DhanHQ data recorder (Windows)
rem  Records live NIFTY / BANKNIFTY data. It NEVER places orders.
rem
rem  Before the first run:
rem    1. Run run.bat once (it sets up Python).
rem    2. Put your DhanHQ details in .env (same folder as this file):
rem         DHAN_CLIENT_ID=your client id
rem         DHAN_ACCESS_TOKEN=token from web.dhan.co (renew it each day)
rem  Each trading day: start this before 09:15 IST and leave it running.
rem  Then in the app: Session... > LIVE: follow the DhanHQ recorder.
rem
rem  Other commands:  record.bat fetch-master   (test the connection)
rem                   record.bat dq             (data-quality report)
rem ======================================================================
setlocal EnableExtensions
chcp 65001 >nul
title QuantumEdge AI - DhanHQ recorder (no orders)
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "RPY="
if exist ".venv\Scripts\python.exe" set "RPY=%~dp0.venv\Scripts\python.exe"
if not defined RPY if exist ".python\python.exe" set "RPY=%~dp0.python\python.exe"
if not defined RPY (
  echo  Run run.bat once first to set up Python.
  pause
  exit /b 1
)
findstr /b /c:"DHAN_ACCESS_TOKEN=" ".env" >nul 2>&1
if errorlevel 1 (
  echo  .env has no DHAN_ACCESS_TOKEN line. Copy .env.example to .env and fill in
  echo  DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN, then run this again.
  pause
  exit /b 1
)
"%RPY%" -m pip install --disable-pip-version-check --no-warn-script-location -q "websockets>=12" "httpx>=0.27"
if errorlevel 1 (
  echo  Could not install the recorder dependencies. Check the internet connection.
  pause
  exit /b 1
)
echo.
echo  DhanHQ recorder starting. Data goes to %~dp0data\sessions
echo  Keep this window open until 15:35 IST. Ctrl+C stops early and still saves.
echo.
"%RPY%" "%~dp0tools\record.py" %*
echo.
pause
