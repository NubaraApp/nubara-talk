#Requires -Version 7.3
param([Parameter(Mandatory)][string]$Installer)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$installDir = Join-Path $env:RUNNER_TEMP 'Nubara Talk smoke'
$logs = Join-Path $env:RUNNER_TEMP 'nubara-smoke-logs'
$appData = Join-Path $env:LOCALAPPDATA 'com.nubara-talk.app'
New-Item -ItemType Directory -Path $logs -Force | Out-Null
$probe = (Resolve-Path (Join-Path $PSScriptRoot 'windows-smoke.py')).Path
$setup = Start-Process -FilePath (Resolve-Path $Installer).Path -ArgumentList "/S /D=$installDir" -Wait -PassThru
if ($setup.ExitCode -ne 0) { throw "NSIS exited with code $($setup.ExitCode)." }

$python = Join-Path $installDir 'sidecar/python/python.exe'
$app = Get-ChildItem $installDir -File -Filter '*.exe' |
    Where-Object { $_.Name -ne 'uninstall.exe' } |
    Select-Object -First 1
if (!$app -or !(Test-Path $python)) { throw 'The installer did not deploy the app and Python runtime.' }

$process = $null
Push-Location $env:RUNNER_TEMP
try {
    Remove-Item Env:NUBARA_ROOT -ErrorAction SilentlyContinue
    $gitOpenSsl = Join-Path $env:ProgramFiles 'Git/usr/bin'
    if (!(Get-Command openssl -ErrorAction SilentlyContinue)) {
        $env:PATH = "$gitOpenSsl;$env:PATH"
    }
    New-Item -ItemType Directory -Path $appData -Force | Out-Null
    Push-Location $appData
    try {
        & $python -X utf8 -m src.ui.lan 127.0.0.1
    } finally {
        Pop-Location
    }
    $process = Start-Process -FilePath $app.FullName -WorkingDirectory $env:RUNNER_TEMP -PassThru
    & $python -X utf8 $probe (Join-Path $appData 'data/lan/pair.json')
    $process.Refresh()
    if ($process.HasExited) { throw 'The desktop app exited during startup.' }
    if (!(Test-Path (Join-Path $appData 'data/nubara.sqlite'))) {
        throw 'The app did not create the database in the user data directory.'
    }
} finally {
    $sidecarLog = Join-Path $appData 'sidecar.log'
    if (Test-Path $sidecarLog) { Copy-Item $sidecarLog $logs }
    if ($process -and !$process.HasExited) { Stop-Process -Id $process.Id -Force }
    Pop-Location
}
