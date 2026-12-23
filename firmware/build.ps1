[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('battery','workstation_stream','desk_s3','desk_phone')]
    [string]$Profile,
    [string]$Port,
    [switch]$UploadOnly,
    [ValidateSet('0','1')]
    [string]$BoardProd = '1'
)
$ErrorActionPreference='Stop'
$cli = Join-Path $env:ProgramFiles 'Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe'
if (-not (Test-Path -LiteralPath $cli)) {
    $cli = (Get-Command arduino-cli -ErrorAction Stop).Source
}
if ($UploadOnly -and -not $Port) { throw '-UploadOnly requires -Port COMx' }
$desk = $Profile -in @('desk_s3','desk_phone')
$fqbn = if ($desk) {
    'esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi'
} else {
    'esp32:esp32:esp32c3:CDCOnBoot=cdc,FlashMode=dio'
}
$sketch = if ($desk) { 'firmware/desk_s3' } else { 'firmware/node_c3' }
$output = "build/phase2/$Profile"
$flags = @()
if ($Profile -eq 'desk_phone') {
    $key = Join-Path $PSScriptRoot 'desk_s3/phone_key.local.h'
    if (-not $UploadOnly -and -not (Test-Path $key)) {
        throw "Run workstation.tools.phone_pair to generate the private demo key first."
    }
    $flags = @('--build-property','compiler.cpp.extra_flags=-DLOCKBOX_PHONE=1')
}
if (-not $desk) {
    if ($BoardProd -eq '0') { $output += '_bench' }
    $defines = "-DBOARD_PROD=$BoardProd"
    if ($Profile -eq 'workstation_stream') {
        $defines += ' -DNODE_C3_WORKSTATION_STREAM=1'
    }
    $flags = @('--build-property',"compiler.cpp.extra_flags=$defines")
}
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if (-not $UploadOnly) {
        & $cli compile -j 6 --libraries firmware/libraries --fqbn $fqbn @flags --output-dir $output $sketch
        if ($LASTEXITCODE -ne 0) { throw "Compilation failed for $Profile" }
    }
    if ($Port) {
        & $cli upload --fqbn $fqbn --input-dir $output --port $Port $sketch
        if ($LASTEXITCODE -ne 0) { throw "Upload failed on $Port" }
    }
} finally {
    Pop-Location
}
