#Requires -Version 7.3
# Run from an x64 PowerShell with Python 3.12, Node and the Rust MSVC toolchain installed.
param([string]$Python = 'python.exe')

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

Push-Location (Join-Path $PSScriptRoot '..')
try {
    $root = (Get-Location).Path
    $runtime = Join-Path $root 'build/windows-sidecar'
    $pythonRuntime = Join-Path $runtime 'python'
    $venv = Join-Path $root 'build/windows-packaging-venv'
    & $Python -c "import sys, struct; assert sys.platform == 'win32' and sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8, 'Python 3.12 x64 required'"
    $pythonHome = & $Python -c 'import sys; print(sys.base_prefix)'
    foreach ($directory in @($runtime, $venv)) {
        if (Test-Path $directory) { Remove-Item -Recurse -Force $directory }
    }
    New-Item -ItemType Directory -Path $pythonRuntime -Force | Out-Null

    & $Python -m venv $venv
    $venvPython = Join-Path $venv 'Scripts/python.exe'
    & $venvPython -m pip install --only-binary=:all: --index-url https://download.pytorch.org/whl/cpu torch torchaudio
    & $venvPython -m pip install --only-binary=:all: -r requirements.txt
    & $venvPython -m pip check

    # Isolate the shipped interpreter from Python installations on the target PC.
    Copy-Item -Path (Join-Path $pythonHome '*.dll'), (Join-Path $pythonHome 'python.exe'), (Join-Path $pythonHome 'LICENSE.txt') -Destination $pythonRuntime
    Copy-Item -Recurse (Join-Path $pythonHome 'DLLs') $pythonRuntime
    $library = New-Item -ItemType Directory -Path (Join-Path $pythonRuntime 'Lib')
    Get-ChildItem (Join-Path $pythonHome 'Lib') -Exclude site-packages, '__pycache__', test, tests, idlelib, tkinter, turtledemo, ensurepip |
        Copy-Item -Recurse -Destination $library.FullName
    Copy-Item -Recurse (Join-Path $venv 'Lib/site-packages') $library.FullName
    @('.', 'DLLs', 'Lib', 'Lib\site-packages', '..', 'import site') |
        Set-Content -Encoding ascii (Join-Path $pythonRuntime 'python312._pth')

    # Ship the redistributable MSVC DLLs app-local for the Python extension wheels.
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
    $visualStudio = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (!$visualStudio) { throw 'Visual Studio C++ Build Tools could not be located.' }
    $redist = Get-ChildItem (Join-Path $visualStudio 'VC/Redist/MSVC') -Directory |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
        Sort-Object { [version]$_.Name } -Descending |
        ForEach-Object { Get-ChildItem (Join-Path $_.FullName 'x64') -Directory -Filter 'Microsoft.VC*.CRT' -ErrorAction SilentlyContinue } |
        Select-Object -First 1
    if (!$redist) { throw 'MSVC x64 redistributable DLLs could not be located.' }
    Copy-Item (Join-Path $redist.FullName '*.dll') $pythonRuntime

    $application = New-Item -ItemType Directory -Path (Join-Path $runtime 'src')
    foreach ($item in @('__init__.py', 'audio', 'llm', 'screen', 'store', 'stt', 'translate')) {
        Copy-Item -Recurse (Join-Path $root "src/$item") $application.FullName
    }
    $ui = New-Item -ItemType Directory -Path (Join-Path $application.FullName 'ui')
    Copy-Item -Path src/ui/__init__.py, src/ui/server.py, src/ui/lan.py, src/ui/viewer.py -Destination $ui.FullName
    $config = New-Item -ItemType Directory -Path (Join-Path $runtime 'config')
    Copy-Item config/prompts.yaml $config.FullName
    Get-ChildItem $runtime -Directory -Filter '__pycache__' -Recurse | Remove-Item -Force -Recurse

    & (Join-Path $pythonRuntime 'python.exe') -B -X utf8 -m src.ui.server --help
    & npm.cmd ci
    $bundleConfig = Join-Path $root "src-tauri/windows-installer.conf.json"
    & npm.cmd run build -- --target x86_64-pc-windows-msvc --bundles nsis --config $bundleConfig -- --locked
} finally {
    Pop-Location
}
