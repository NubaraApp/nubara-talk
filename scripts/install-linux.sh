#!/usr/bin/env bash
# Instala Nubara Talk en Linux (Debian/Ubuntu x86-64) con un solo comando:
#
#   curl -fsSL https://raw.githubusercontent.com/NubaraApp/nubara-talk/main/scripts/install-linux.sh | bash
#
# Hace, en orden:
#   1. Instala gh (GitHub CLI) si falta y te pide iniciar sesión la primera vez: el .deb
#      sale del artefacto del último build verde del workflow "Linux app", que GitHub
#      sólo entrega con sesión iniciada.
#   2. Baja e instala el .deb (con parec y libportaudio2).
#   3. Comprueba que el audio del sistema se puede grabar.
#   4. Opcional: Tailscale, servidor SSH y el enlace LAN como visor (pair.json).
#
# Opciones (todas opcionales; sin ellas pregunta lo que haga falta):
#   --deb ARCHIVO      instala ese .deb en vez de bajarlo
#   --viewer PAIR      usa este equipo como visor con el pair.json del anfitrión
#   --tailscale        instala Tailscale e inicia sesión, sin preguntar
#   --ssh              instala y activa el servidor SSH, sin preguntar
#   --yes              responde que no a lo opcional que no se pasó por opción
set -euo pipefail

REPO=NubaraApp/nubara-talk
ARTIFACT=Nubara-Talk-Linux-x64
DATA="$HOME/.local/share/com.nubara-talk.app"

deb="" viewer="" tailscale=ask ssh=ask assume=no
while [ $# -gt 0 ]; do
  case "$1" in
    --deb) deb=$(realpath "$2"); shift ;;
    --viewer) viewer=$(realpath "$2"); shift ;;
    --tailscale) tailscale=yes ;;
    --ssh) ssh=yes ;;
    --yes) assume=yes ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\n\033[1;34m==>\033[0m %s\n' "$*"; }
ok() { printf '    \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '    \033[33m!\033[0m %s\n' "$*"; }
die() { printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# Con `curl | bash` la entrada es el script: las preguntas se leen de la terminal.
ask() {
  local answer
  [ "$assume" = yes ] && return 1
  [ -r /dev/tty ] || return 1
  read -r -p "    $1 [s/N] " answer < /dev/tty || return 1
  [[ "$answer" =~ ^[sSyY] ]]
}

# --- Comprobaciones -----------------------------------------------------------------
[ "$(id -u)" -ne 0 ] || die "Córrelo con tu usuario, no como root: pide sudo cuando hace falta."
command -v apt-get > /dev/null || die "Este instalador es para Debian/Ubuntu. En otras distros todavía no hay paquete (docs/LINUX.md)."
[ "$(uname -m)" = x86_64 ] || die "El paquete es sólo para x86-64 (este equipo es $(uname -m))."
sudo -v || die "Hace falta sudo para instalar paquetes."

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Ya instalado y sin --deb: actualizar es opcional (por ejemplo, al volver a correrlo
# sólo para --viewer).
installed=no
dpkg-query -W -f='${Status}' nubara-talk 2> /dev/null | grep -q "install ok installed" && installed=yes
update=yes
if [ "$installed" = yes ] && [ -z "$deb" ]; then
  say "Nubara Talk ya está instalado ($(dpkg-query -W -f='${Version}' nubara-talk))"
  ask "¿Bajar e instalar el último build?" || update=no
fi

# --- 1. Bajar el .deb ---------------------------------------------------------------
if [ "$update" = yes ] && [ -z "$deb" ]; then
  say "Preparando GitHub CLI para bajar el paquete"
  if ! command -v gh > /dev/null; then
    sudo apt-get update -qq
    sudo apt-get install -y -qq curl ca-certificates > /dev/null
    curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      | sudo tee /usr/share/keyrings/githubcli-archive-keyring.gpg > /dev/null
    sudo chmod go+r /usr/share/keyrings/githubcli-archive-keyring.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      | sudo tee /etc/apt/sources.list.d/github-cli.list > /dev/null
    sudo apt-get update -qq
    sudo apt-get install -y -qq gh > /dev/null
  fi
  ok "gh $(gh --version | head -1 | awk '{print $3}')"

  if ! gh auth status -h github.com > /dev/null 2>&1; then
    say "Inicia sesión en GitHub (una sola vez): se abre el navegador con un código"
    gh auth login -h github.com -p https -w < /dev/tty
  fi
  ok "sesión de GitHub iniciada"

  say "Buscando el último build verde de Linux"
  run=$(gh run list -R "$REPO" -w linux.yml -b main -s success -L 1 \
    --json databaseId,headSha,createdAt --jq '.[0] | "\(.databaseId) \(.headSha[0:7]) \(.createdAt)"')
  [ -n "$run" ] || die "No hay ningún build verde del workflow \"Linux app\" en main todavía."
  read -r run_id sha created <<< "$run"
  ok "build $run_id (commit $sha, $created)"

  say "Bajando el paquete (~400 MB)"
  gh run download "$run_id" -R "$REPO" -n "$ARTIFACT" -D "$work"
  deb=$(find "$work" -name '*.deb' | head -1)
  [ -n "$deb" ] || die "El artefacto no trae un .deb."
fi
# --- 2. Instalar --------------------------------------------------------------------
package=nubara-talk
if [ "$update" = yes ]; then
  ok "$(basename "$deb")"
  say "Instalando Nubara Talk"
  # apt instala también las dependencias que declara el paquete (parec, libportaudio2).
  # --reinstall: todos los builds dicen 0.1.0, y sin esto apt da por "ya instalada" la
  # versión vieja y no reemplaza nada.
  sudo apt-get install -y -q --reinstall "$deb"
  package=$(dpkg-deb -f "$deb" Package)
fi
python=$(dpkg -L "$package" | grep '/sidecar/python/bin/python3$')
ok "instalado; Python del motor en $python"
mkdir -p "$DATA"

# --- 3. Audio del sistema -----------------------------------------------------------
say "Comprobando el audio del sistema"
if bytes=$(timeout 3 parec --device=@DEFAULT_MONITOR@ --raw --format=s16le --rate=16000 --channels=1 2> /dev/null | wc -c) && [ "$bytes" -gt 0 ]; then
  ok "el monitor de la salida por defecto se puede grabar"
else
  warn "parec no pudo grabar el monitor de la salida. ¿Corre PulseAudio o PipeWire con pipewire-pulse?"
  warn "Sin eso la pista \"Ellos\" queda vacía; el micrófono funciona igual."
fi
if [ "${XDG_SESSION_TYPE:-}" = wayland ]; then
  warn "Sesión Wayland: para compartir la pantalla entra con \"Ubuntu en Xorg\". Como visor no importa."
fi

# --- 4. Opcionales ------------------------------------------------------------------
if [ "$tailscale" = yes ] || { [ "$tailscale" = ask ] && ask "¿Instalar Tailscale para conectar con equipos fuera de esta red?"; }; then
  say "Tailscale"
  command -v tailscale > /dev/null || curl -fsSL https://tailscale.com/install.sh | sh
  sudo tailscale up < /dev/tty
  ok "IP de Tailscale: $(tailscale ip -4 | head -1)"
fi

if [ "$ssh" = yes ] || { [ "$ssh" = ask ] && ask "¿Activar el servidor SSH (para soporte remoto)?"; }; then
  say "Servidor SSH"
  sudo apt-get install -y -qq openssh-server > /dev/null
  sudo systemctl enable --now ssh
  ok "SSH activo en el puerto 22 para el usuario $USER"
fi

if [ -n "$viewer" ]; then
  say "Enlace LAN como visor"
  [ -f "$viewer" ] || die "No existe $viewer"
  mkdir -p "$DATA/data/lan"
  install -m 600 "$viewer" "$DATA/data/lan/viewer.json"
  ok "enlace copiado a $DATA/data/lan/viewer.json (sólo tu usuario puede leerlo)"
fi

if command -v ufw > /dev/null && sudo ufw status | grep -q "Status: active"; then
  if ask "El firewall (ufw) está activo. ¿Abrir el puerto 8776 para que este equipo sea anfitrión LAN?"; then
    sudo ufw allow 8776/tcp > /dev/null
    ok "puerto 8776/tcp abierto"
  fi
fi

# --- Listo --------------------------------------------------------------------------
cat <<EOF

$(printf '\033[1;32m')Nubara Talk quedó instalado.$(printf '\033[0m')

  Abrir:            busca "Nubara Talk" en el menú, o corre  nubara-talk
  Datos y log:      $DATA  (sidecar.log)
  Ser anfitrión:    cd "$DATA" && "$python" -m src.ui.lan tailscale
  Ser visor:        vuelve a correr este instalador con  --viewer /ruta/al/pair.json
EOF

if ask "¿Abrir Nubara Talk ahora?"; then
  nohup nubara-talk > /dev/null 2>&1 &
fi
