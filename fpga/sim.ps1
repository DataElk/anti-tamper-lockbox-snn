#Requires -Version 5.1
<#
.SYNOPSIS
    Runs bit-exact Icarus Verilog simulations for snn_core and tang_top UART wrapper.
#>

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot

try {
    # let local dlls load if we bundled them here
    $LocalDepBin = Join-Path $RepoRoot "fpga\build\iverilog-deps\ucrt64\bin"
    if (Test-Path $LocalDepBin) {
        $env:PATH = "$LocalDepBin;$env:PATH"
    }

    # check common windows install folders if not on path
    $SearchDirs = @(
        "C:\msys64\ucrt64\bin",
        "C:\msys64\mingw64\bin",
        "C:\iverilog\bin"
    )
    if (-not (Get-Command iverilog -ErrorAction SilentlyContinue)) {
        foreach ($dir in $SearchDirs) {
            if (Test-Path (Join-Path $dir "iverilog.exe")) {
                $env:PATH = "$dir;$env:PATH"
                break
            }
        }
    }

    $iverilogCmd = Get-Command iverilog -ErrorAction SilentlyContinue
    $vvpCmd      = Get-Command vvp -ErrorAction SilentlyContinue

    if (-not $iverilogCmd -or -not $vvpCmd) {
        Write-Host "`n[BLOCKED] 'iverilog' / 'vvp' not found." -ForegroundColor Yellow
        Write-Host '  & "C:\msys64\usr\bin\pacman.exe" -S --needed --noconfirm mingw-w64-ucrt-x86_64-iverilog mingw-w64-ucrt-x86_64-bzip2' -ForegroundColor Green
        exit 2
    }

    New-Item -ItemType Directory -Force -Path "fpga/build" | Out-Null

    # regenerate vector files if they arent there yet
    if (-not (Test-Path "fpga/tb/vectors/expected.mem")) {
        Write-Host "=== Generating Missing Golden Vectors ===" -ForegroundColor Cyan
        python ml/snn.py
        if ($LASTEXITCODE -ne 0) { throw "Python golden vector generation failed." }
    }

    Write-Host "=== [1/2] Compiling & Simulating snn_core (Event-Skipping + Golden Suite) ===" -ForegroundColor Cyan
    Write-Host ("Using: " + $iverilogCmd.Source)
    & $iverilogCmd.Source -g2001 -Wall -o "fpga/build/tb_snn_core.vvp" "fpga/rtl/snn_core.v" "fpga/tb/tb_snn_core.v"
    if ($LASTEXITCODE -ne 0) { throw "iverilog compilation of tb_snn_core failed." }

    $coreOut = & $vvpCmd.Source "fpga/build/tb_snn_core.vvp" 2>&1
    $coreOut | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "vvp tb_snn_core exited with code $LASTEXITCODE." }
    if (($coreOut -match "\[FAIL") -or -not ($coreOut -match "\[SUCCESS\] 100% BIT-EXACT MATCH")) {
        throw "Bit-exact snn_core verification failed!"
    }

    if ((Test-Path "fpga/rtl/tang_top.v") -and (Test-Path "fpga/tb/tb_tang_top.v")) {
        Write-Host "`n=== [2/2] Compiling & Simulating tang_top (27 MHz 115200 8N1 UART Framing) ===" -ForegroundColor Cyan
        & $iverilogCmd.Source -g2001 -Wall -o "fpga/build/tb_tang_top.vvp" "fpga/rtl/snn_core.v" "fpga/rtl/tang_top.v" "fpga/tb/tb_tang_top.v"
        if ($LASTEXITCODE -ne 0) { throw "iverilog compilation of tb_tang_top failed." }

        $uartOut = & $vvpCmd.Source "fpga/build/tb_tang_top.vvp" 2>&1
        $uartOut | ForEach-Object { Write-Host $_ }
        if ($LASTEXITCODE -ne 0) { throw "vvp tb_tang_top exited with code $LASTEXITCODE." }
        if (($uartOut -match "\[FAIL") -or -not ($uartOut -match "\[SUCCESS\] UART FRAMING")) {
            throw "Bit-exact tang_top UART verification failed!"
        }
    }

    Write-Host "`n[OK] All FPGA RTL Simulations PASSED." -ForegroundColor Green
}
finally {
    Pop-Location
}
