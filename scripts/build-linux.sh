#!/usr/bin/env bash
# Build de la app completa para Linux: .deb (ADR-053). Sin AppImage: linuxdeploy falla
# con las librerías del Python empaquetado.
#
# Igual que el instalador de Windows, el bundle trae su propio Python con el motor entero
# (captura, Whisper, NLLB, Silero, enlace LAN y pantalla): no usa el Python del sistema.
# El intérprete es un python-build-standalone que instala uv, porque es reubicable: corre
# desde /usr/lib/... sin rutas fijas.
#
# Requiere uv, Node, Rust y las dependencias de Tauri para Linux (ver docs/LINUX.md).
# SIDECAR_ONLY=1 arma sólo build/linux-sidecar, sin Node ni Rust: sirve para probar el
# motor en un contenedor.
set -euo pipefail

cd "$(dirname "$0")/.."
root=$(pwd)
out=build/linux-sidecar
pythons=build/linux-pythons
version=${PYTHON_VERSION:-3.12}

rm -rf "$out" "$pythons"
mkdir -p "$out"

uv python install "$version" --install-dir "$pythons" --no-bin
source_python=$(find "$pythons" -maxdepth 1 -type d -name "cpython-$version*" | head -1)
[ -n "$source_python" ] || { echo "uv no instaló CPython $version" >&2; exit 1; }
# -L: sin enlaces simbólicos, para que el bundler los copie como archivos.
cp -rL "$source_python" "$out/python"
python="$root/$out/python/bin/python3"
# uv marca su Python como administrado externamente; este es nuestro, se le instala todo.
find "$out/python/lib" -maxdepth 2 -name EXTERNALLY-MANAGED -delete

"$python" -m pip install --quiet --upgrade pip
# torch CPU: el de PyPI trae CUDA y pesa varios GB. Silero lo importa aunque corra en ONNX.
"$python" -m pip install --quiet --only-binary=:all: \
  --index-url https://download.pytorch.org/whl/cpu torch
"$python" -m pip install --quiet --only-binary=:all: -r requirements.txt
"$python" -m pip check

mkdir -p "$out/src/ui" "$out/config"
cp src/__init__.py "$out/src/"
for item in audio llm screen store stt translate; do
  cp -r "src/$item" "$out/src/"
done
cp src/ui/__init__.py src/ui/server.py src/ui/lan.py src/ui/viewer.py "$out/src/ui/"
cp config/prompts.yaml "$out/config/"
# Los helpers nativos de otras plataformas no sirven acá.
rm -f "$out/src/audio/tap_helper.swift"
find "$out" -name '__pycache__' -prune -exec rm -rf {} +
find "$out/python" -depth -type d \( -name test -o -name tests -o -name idlelib \
  -o -name tkinter -o -name turtledemo \) -path '*/lib/python*' -prune -exec rm -rf {} +

# El sidecar tiene que arrancar sin nada del proyecto ni del sistema: desde /, para que
# `-c` no importe el `src` del checkout. Necesita libportaudio2 instalado.
(cd / && env -i PATH=/usr/bin:/bin HOME="$HOME" PYTHONPATH="$root/$out" \
  "$python" -B -X utf8 -c "import src.audio.pulse, faster_whisper, ctranslate2, mss; import src.ui.server as s; assert s.__file__.startswith('$root/$out'), s.__file__; print('sidecar OK')")
du -sh "$out"

if [ "${SIDECAR_ONLY:-0}" = 1 ]; then
  exit 0
fi

npm ci
npm run build -- --bundles deb --config src-tauri/linux-app.conf.json
