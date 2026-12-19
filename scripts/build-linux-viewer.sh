#!/usr/bin/env bash
# Build del visor LAN para Linux: .deb y AppImage (ADR-051).
#
# El bundle no trae Python ni el motor: sólo src/ui/{lan,viewer}.py y websockets puro.
# Corre con el python3 del sistema (>= 3.10). Requiere Node, Rust y las dependencias de
# Tauri para Linux (ver docs/LINUX.md).
set -euo pipefail

cd "$(dirname "$0")/.."
out=build/linux-sidecar
python=${PYTHON:-python3}

rm -rf "$out"
mkdir -p "$out/src/ui"
cp src/__init__.py "$out/src/"
cp src/ui/__init__.py src/ui/lan.py src/ui/viewer.py "$out/src/ui/"

# Rueda py3-none-any: sirve para cualquier python3 >= 3.10, sin compilar nada.
"$python" -m pip install --quiet --target "$out" --no-deps --only-binary=:all: \
  --platform any --implementation py --python-version 3.10 "websockets>=15"
find "$out" -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "$out"/bin

# El sidecar tiene que importar sin nada del venv del proyecto.
env -i PATH="$PATH" PYTHONPATH="$out" "$python" -c \
  "import src.ui.viewer, websockets; print('visor OK, websockets', websockets.__version__)"

npm ci
npm run build -- --bundles deb,appimage --config src-tauri/linux-viewer.conf.json
