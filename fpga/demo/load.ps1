# volatile sram only double check device id before flashing
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$python = Join-Path $root "workstation/.venv/Scripts/python.exe"
$bin = Join-Path $root "build/gowin/Gowin_V1.9.11.03_Education_x64/Programmer/bin/programmer_cli.exe"
if (-not (Test-Path $bin)) { $bin = (Get-Command programmer_cli.exe).Source }
Push-Location $root
try {
    $port = & $python -B -c "from workstation.bridge.tang import find_device; print(find_device() or '')"
    if (-not $port) { throw "No unique Tang USB UART detected." }
    $cable = @("--cable","USB Debugger A","--channel","0","--location","0")
    $scan = & $bin --scan @cable
    if (($scan -join " ") -notmatch "0x1100481B" -or ($scan -join " ") -notmatch "\b1 device\(s\) found") { throw "Expected one GW1NR-9C." }
    $image = Join-Path $PSScriptRoot "lockbox.fs"
    Write-Host "Loading Tang Nano 9K SRAM, UART $port"
    $report = & $bin --device GW1NR-9C --run 2 --fsFile $image @cable
    if (($report -join " ") -notmatch "Finished\." -or ($report -join " ") -match "Error:") { throw "SRAM program failed." }
    & $python -B -c "from workstation.bridge.tang import Tang; t=Tang(False); t.check(); print(t.state()); ok=t.port is not None; t.close(); raise SystemExit(0 if ok else 1)"
    if ($LASTEXITCODE -ne 0) { throw "UART verification failed." }
} finally { Pop-Location }
