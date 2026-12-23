@echo off
setlocal
cd /d "%~dp0.."
set "LOCKBOX_SNN=hybrid"
set "LOCKBOX_PC=0"
set "LOCKBOX_REPLAY=0"
set "BROWSER="
set "RELOAD=0"
for %%a in (%*) do (
 if /i "%%~a"=="--direct" set "LOCKBOX_SNN=direct"
 if /i "%%~a"=="--pc" set "LOCKBOX_PC=1"
 if /i "%%~a"=="--replay" set "LOCKBOX_REPLAY=1"
 if /i "%%~a"=="--browser" set "BROWSER=--browser"
 if /i "%%~a"=="--reload" set "RELOAD=1"
)
if not exist workstation\.venv\Scripts\python.exe (
 py -3.11 -m venv workstation\.venv || exit /b 1
)
workstation\.venv\Scripts\python -m pip install --disable-pip-version-check -q numpy==2.4.6 pyserial==3.5 || exit /b 1
if "%RELOAD%"=="1" if "%LOCKBOX_PC%"=="0" (
 powershell.exe -NoProfile -ExecutionPolicy Bypass -File fpga\demo\load.ps1 || exit /b 1
)
call workstation\start.cmd %BROWSER%
