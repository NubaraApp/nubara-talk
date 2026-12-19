# Requiere Python 3.12 x64, Node, Rust MSVC y las herramientas de compilación de C++.
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    $python = '.\.venv\Scripts\python.exe'
    if (!(Test-Path $python)) {
        & py -3.12 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno con Python 3.12.' }
    }
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias de Python.' }
    & npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias de Node.' }
    Write-Host 'Listo. Ejecuta npm run dev desde esta carpeta.'
} finally {
    Pop-Location
}
