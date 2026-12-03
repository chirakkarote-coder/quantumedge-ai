@echo off
rem Runs the QuantumEdge AI test suite in the same private environment as run.bat.
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run run.bat once first to create the environment.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "backend\requirements-dev.txt"
pushd backend
"..\.venv\Scripts\python.exe" -m pytest -q
popd
pause
