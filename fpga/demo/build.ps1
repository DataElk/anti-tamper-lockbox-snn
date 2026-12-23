# build in a temp folder and flash using load ps1
$ErrorActionPreference="Stop"
$root=(Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$sh=Join-Path $root "build/gowin/Gowin_V1.9.11.03_Education_x64/IDE/bin/gw_sh.exe"
if (-not (Test-Path $sh)) { $sh=(Get-Command gw_sh.exe).Source }
$dir=New-Item -ItemType Directory -Force -Path (Join-Path $root "build/tang27")
Copy-Item -Path "$root/fpga/rtl/*.v","$root/fpga/tang_nano_9k.cst","$root/fpga/tb/vectors/weights.mem","$PSScriptRoot/build.tcl","$PSScriptRoot/clock.sdc" -Destination $dir.FullName
Push-Location $dir.FullName
try {
    & $sh build.tcl
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path impl/pnr/lockbox.fs)) { throw "Gowin build failed" }
    Write-Host "Check timing in impl/pnr/lockbox_tr_content.html before copying the new .fs into fpga/demo."
} finally { Pop-Location }
