#!/usr/bin/env bash
# Compila la app de macOS y la firma con un requisito estable. Ver ADR-057.
#
#   scripts/build-mac.sh            compila y firma
#   scripts/build-mac.sh --install  además la copia a /Applications (la anterior va a la
#                                   Papelera)
#
# Por qué no alcanza con `npx tauri build`:
#
# - El linker de las Command Line Tools de macOS 27 arma dylibs rotos para los proc-macro
#   ("mis-aligned LINKEDIT string pool"). El de Xcode anda: se compila con DEVELOPER_DIR.
# - Tauri firma ad-hoc, y una firma ad-hoc tiene como requisito el hash exacto del
#   binario (`designated => cdhash H"..."`). macOS guarda los permisos de grabación de
#   pantalla y de audio contra ese requisito, así que cada compilación es otra app y los
#   pierde. Acá se vuelve a firmar ad-hoc con el requisito `identifier
#   "com.nubara-talk.app"`: el permiso se da una vez y sobrevive a las compilaciones.
#   Contra: cualquier programa firmado con ese identificador heredaría el permiso. Para
#   repartir la app hace falta una identidad de Apple de verdad.
set -euo pipefail

cd "$(dirname "$0")/.."

ID="com.nubara-talk.app"
APP="src-tauri/target/release/bundle/macos/Nubara Talk.app"
XCODE="/Applications/Xcode.app/Contents/Developer"

if [[ -d "$XCODE" ]]; then
  export DEVELOPER_DIR="$XCODE"
else
  echo "Aviso: no está Xcode; con el linker de las Command Line Tools la compilación puede fallar." >&2
fi
export CARGO_PROFILE_RELEASE_BUILD_OVERRIDE_STRIP=false

npx tauri build --bundles app

codesign --force --deep --sign - \
  --identifier "$ID" \
  --requirements "=designated => identifier \"$ID\"" \
  "$APP"
codesign --verify --deep --strict "$APP"
echo "Firmada: $(codesign -d -r- "$APP" 2>&1 | grep designated)"

if [[ "${1:-}" == "--install" ]]; then
  osascript -e 'quit app "Nubara Talk"' 2>/dev/null || true
  sleep 2
  if [[ -d "/Applications/Nubara Talk.app" ]]; then
    mv "/Applications/Nubara Talk.app" "$HOME/.Trash/Nubara Talk $(date +%Y%m%d-%H%M%S).app"
  fi
  cp -R "$APP" /Applications/
  echo "Instalada en /Applications/Nubara Talk.app"
fi
