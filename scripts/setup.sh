#!/usr/bin/env bash
# Crea el venv, instala dependencias y chequea el ruteo de audio.
# Idempotente: se puede correr las veces que haga falta.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PY_BIN="${PY_BIN:-}"
if [[ -z "$PY_BIN" ]]; then
  for candidate in python3.12 /opt/homebrew/bin/python3.12 python3.13 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      PY_BIN="$(command -v "$candidate")"
      break
    fi
  done
fi

if [[ -z "$PY_BIN" ]]; then
  echo "ERROR: no encontré ningún Python. Instalá: brew install python@3.12" >&2
  exit 1
fi

PY_VER="$("$PY_BIN" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if [[ "$("$PY_BIN" -c 'import sys; print(sys.version_info >= (3, 11))')" != "True" ]]; then
  echo "ERROR: $PY_BIN es Python $PY_VER. Hace falta 3.11+." >&2
  echo "       brew install python@3.12 && PY_BIN=\$(brew --prefix)/bin/python3.12 $0" >&2
  exit 1
fi

echo "==> Python: $PY_BIN ($PY_VER)"

if [[ ! -d .venv ]]; then
  echo "==> Creando .venv"
  "$PY_BIN" -m venv .venv
else
  echo "==> .venv ya existe"
fi

echo "==> Instalando dependencias"
./.venv/bin/python -m pip install --quiet --upgrade pip
./.venv/bin/python -m pip install --quiet -r requirements.txt

echo
echo "==> Chequeo de audio"

# La app no crea ni cambia dispositivos: el audio del sistema sale del process tap de
# Core Audio, que se cuelga de la salida que la Mac ya tiene puesta. Lo único que hace
# falta es macOS 14.4+, swiftc para compilar el helper, y un micrófono real.

OS_VER="$(sw_vers -productVersion)"
if [[ "$(printf '%s\n14.4\n' "$OS_VER" | sort -V | head -1)" == "14.4" ]]; then
  echo "  [ok]   macOS $OS_VER — el process tap está disponible"
else
  echo "  [FALTA] macOS $OS_VER — el process tap necesita 14.4 o más nuevo"
fi

if command -v swiftc >/dev/null 2>&1 || [[ -x /usr/bin/swiftc ]]; then
  echo "  [ok]   swiftc disponible para compilar el helper de captura"
else
  echo "  [FALTA] no hay swiftc. Corré: xcode-select --install"
fi

./.venv/bin/python - <<'PYEOF'
import sys

try:
    from src.audio.devices import default_input_device, is_virtual_input, list_input_devices
except Exception as exc:  # noqa: BLE001 - el mensaje al usuario importa más que el tipo
    print(f"  [FALLO] no pude leer los dispositivos: {exc}")
    sys.exit(0)

inputs = list_input_devices()
try:
    index, aviso = default_input_device()
    name = next(d["name"] for d in inputs if int(d["index"]) == index)
    if aviso:
        print(f"  [aviso] {aviso}")
    else:
        print(f"  [ok]   micrófono: {name}")
except Exception as exc:  # noqa: BLE001
    print(f"  [FALTA] {exc}")

print("  [info] entradas disponibles:")
for d in inputs:
    marca = "  (virtual, se saltea)" if is_virtual_input(str(d["name"])) else ""
    print(f"           {d['name']}  ({d['max_input_channels']} ch){marca}")
PYEOF

echo
echo "Listo. Siguiente paso:"
echo "  1. source .venv/bin/activate"
echo "  2. npm run dev      # o abrí /Applications/Nubara Talk.app"
echo "  El permiso de grabación de audio del sistema se pide la primera vez."
