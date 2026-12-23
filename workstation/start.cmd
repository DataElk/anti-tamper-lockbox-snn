@echo off
setlocal
cd /d "%~dp0.."
if not exist workstation\.venv\Scripts\python.exe (
  py -3.11 -m venv workstation\.venv || exit /b 1
)
workstation\.venv\Scripts\python -m pip install --disable-pip-version-check -q -r workstation\requirements.txt || exit /b 1
if /i not "%~1"=="--browser" (
  workstation\.venv\Scripts\python -m pip install --disable-pip-version-check -q -r workstation\requirements-gui.txt || echo Cannot install pywebview. Trying the browser fallback.
)
pushd workstation\frontend
if not exist node_modules\vite\bin\vite.js (
  call npm.cmd ci || exit /b 1
)
popd
workstation\.venv\Scripts\python -m workstation.dev %*
