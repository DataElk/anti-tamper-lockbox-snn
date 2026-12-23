@echo off
setlocal
cd /d "%~dp0.."
set "VITE_LOCKBOX_TAKE=review"
set "LOCKBOX_FILM=0"
set "LOCKBOX_SNN=hybrid"
set "LOCKBOX_REPLAY=0"
set "LOCKBOX_PC=0"
for %%a in (%*) do if /i "%%~a"=="--pc" set "LOCKBOX_PC=1"
if not exist workstation\.venv\Scripts\python.exe (
 echo Run workstation\tang.cmd once to install the workstation.
 pause
 exit /b 1
)
workstation\.venv\Scripts\python.exe -m workstation.dev
if errorlevel 1 pause
