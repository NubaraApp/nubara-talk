# Nubara Talk en Linux

En Linux Nubara Talk es la app completa, igual que en macOS y Windows: captura tu
micrófono y el audio del sistema, transcribe, traduce y responde con el LLM. Puede ser
anfitrión del enlace LAN (y compartir su pantalla) o visor de otro equipo. Ver ADR-053.

## Requisitos

- x86-64, glibc 2.35 o más nuevo (Ubuntu 22.04+, Debian 12+, Fedora 36+).
- PulseAudio, o PipeWire con `pipewire-pulse` (lo normal en Ubuntu 22.10+ y Fedora 34+).
- `parec`, del paquete `pulseaudio-utils`: graba el audio del sistema. Sirve también
  con PipeWire. El `.deb` lo instala solo.
- `libportaudio2`: graba el micrófono. El `.deb` lo instala solo.

El bundle trae su propio Python con todo el motor (Whisper, NLLB, Silero, torch CPU):
no usa el Python del sistema. Por eso pesa ~1 GB instalado.

## Instalar

### Con un comando (Debian / Ubuntu)

```bash
curl -fsSL https://raw.githubusercontent.com/NubaraApp/nubara-talk/main/scripts/install-linux.sh | bash
```

El [instalador](../scripts/install-linux.sh):

1. instala `gh` (GitHub CLI) si falta y te pide iniciar sesión en GitHub la primera vez
   (abre el navegador con un código): el `.deb` sale del artefacto del último build verde,
   que GitHub sólo entrega con sesión iniciada;
2. baja e instala el `.deb`, con `parec` y `libportaudio2`;
3. comprueba que el audio del sistema se puede grabar y avisa si la sesión es Wayland;
4. pregunta si instalar Tailscale y activar el servidor SSH, y si abrir el puerto 8776 en
   `ufw` cuando está activo.

Para usar el equipo como visor, pásale el `pair.json` del anfitrión (lo copia a
`viewer.json` con permisos sólo para tu usuario):

```bash
curl -fsSL https://raw.githubusercontent.com/NubaraApp/nubara-talk/main/scripts/install-linux.sh | bash -s -- --viewer ~/pair.json
```

Otras opciones: `--deb ARCHIVO` (instala un `.deb` que ya tengas), `--tailscale` y `--ssh`
(sin preguntar), `--yes` (no a todo lo opcional). Volver a correrlo con Nubara Talk ya
instalado pregunta antes de bajar otra versión.

### A mano

Bajá el `.deb` o el AppImage del artefacto **Nubara-Talk-Linux-x64** del workflow
[Linux app](../.github/workflows/linux.yml) (pestaña Actions del repo).

Debian / Ubuntu:

```bash
sudo apt install ./nubara-talk_0.1.0_amd64.deb
```

AppImage (otras distros: instalá antes `parec` y `libportaudio2` con su gestor de paquetes):

```bash
chmod +x Nubara_Talk_0.1.0_amd64.AppImage
./Nubara_Talk_0.1.0_amd64.AppImage
```

Los datos de la app (base, enlace LAN, modelos, log) quedan en
`~/.local/share/com.nubara-talk.app`. El log del sidecar es `sidecar.log` en esa carpeta.

## Audio

- **Micrófono:** la entrada por defecto del sistema (Configuración > Sonido > Entrada).
  Si la entrada por defecto es un "Monitor of ...", se saltea: eso es el audio del
  sistema, no un micrófono.
- **Audio del sistema:** el monitor de la salida por defecto (`@DEFAULT_MONITOR@`). No
  crea dispositivos ni cambia la salida. Si cambiás de salida (por ejemplo, conectás
  auriculares) en medio de una reunión, pará y volvé a empezar para que la siga.

Para comprobar que el monitor tiene sonido, con algo sonando:

```bash
parec --device=@DEFAULT_MONITOR@ --raw --format=s16le --rate=16000 --channels=1 | head -c 320000 | wc -c
```

Si imprime `320000` en unos 10 segundos, la captura funciona.

## Traducción (NLLB)

Igual que en las otras plataformas, el modelo de traducción se convierte una vez. Con el
Python del bundle, desde la carpeta de datos:

```bash
cd ~/.local/share/com.nubara-talk.app
PY="/usr/lib/Nubara Talk/sidecar/python/bin/python3"
"$PY" -m ctranslate2.converters.transformers --model facebook/nllb-200-distilled-600M \
  --output_dir models/nllb-200-distilled-600M-ct2 --quantization int8 \
  --copy_files tokenizer.json tokenizer_config.json special_tokens_map.json sentencepiece.bpe.model
```

(Con el AppImage, la ruta del Python es la de `sidecar/python/bin/python3` dentro del
AppImage montado; es más simple convertir el modelo en otro equipo y copiar la carpeta.)

Whisper se baja solo la primera vez que grabás.

## Pantalla compartida

Funciona en sesiones **X11**. En **Wayland** (lo normal en Ubuntu y Fedora) el botón
avisa que no puede: la captura en Wayland necesita el portal de escritorio y PipeWire,
que todavía no está. Para compartir, cerrá sesión y entrá con "Ubuntu en Xorg" (o el
equivalente X11 de tu escritorio). Para ser visor, Wayland no importa.

## Enlace LAN

Igual que en las otras plataformas, ver [SETUP_LAN.md](SETUP_LAN.md). Desde la carpeta
de datos, con el Python del bundle:

```bash
cd ~/.local/share/com.nubara-talk.app
"/usr/lib/Nubara Talk/sidecar/python/bin/python3" -m src.ui.lan tailscale
```

Eso deja `data/lan/pair.json` (anfitrión). Para usar este equipo como visor, copiá el
`pair.json` del anfitrión como `data/lan/viewer.json`:

```bash
mkdir -p ~/.local/share/com.nubara-talk.app/data/lan
cp pair.json ~/.local/share/com.nubara-talk.app/data/lan/viewer.json
chmod 600 ~/.local/share/com.nubara-talk.app/data/lan/viewer.json
```

`pair.json` y `viewer.json` son credenciales: quien los tenga puede leer tus reuniones.
No los subas a ningún lado.

Abrí el puerto del enlace si usás firewall (Ubuntu con `ufw`):

```bash
sudo ufw allow 8776/tcp
```

## Compilar

En Ubuntu 22.04 o más nuevo, con Node 22, Rust estable y
[uv](https://docs.astral.sh/uv/):

```bash
sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev build-essential file patchelf libportaudio2
```

```bash
./scripts/build-linux.sh
```

Deja el `.deb` y el AppImage en `src-tauri/target/release/bundle/`. `SIDECAR_ONLY=1`
arma sólo el Python con el motor en `build/linux-sidecar`, sin Node ni Rust.

Prueba de humo del motor empaquetado (la misma que corre CI; necesita una salida de
audio y una pantalla X11, o `xvfb-run -a` y un sink nulo de PulseAudio):

```bash
PYTHONPATH="/usr/lib/Nubara Talk/sidecar" "/usr/lib/Nubara Talk/sidecar/python/bin/python3" scripts/linux-smoke.py
```

## Desde el código

`npm run dev` funciona en Linux con el venv del proyecto (`requirements.txt` más
`libportaudio2` y `pulseaudio-utils` del sistema), igual que en macOS.
