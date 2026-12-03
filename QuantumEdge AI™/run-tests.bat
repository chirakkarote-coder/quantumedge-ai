@echo off
rem Runs the QuantumEdge AI test suite with the same Python that run.bat set up.
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
set "RPY="
if exist ".venv\Scripts\python.exe" set "RPY=%~dp0.venv\Scripts\python.exe"
if not defined RPY if exist ".python\python.exe" set "RPY=%~dp0.python\python.exe"
if not defined RPY (
  echo Run run.bat once first to set up Python.
  pause
  exit /b 1
)
"%RPY%" -m pip install --disable-pip-version-check --no-warn-script-location -q -r "backend\requirements-dev.txt"
pushd backend
"%RPY%" -m pytest -q -p no:cacheprovider
popd
pause
