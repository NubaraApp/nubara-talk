# Nubara Talk en Linux (visor LAN)

En Linux Nubara Talk es un **visor**: muestra en vivo las reuniones que captura un
anfitrión macOS o Windows, por la LAN o por Tailscale. No captura audio, no transcribe y
no corre modelos. Ver ADR-051.

## Instalar

Bajá el `.deb` o el AppImage del artefacto **Nubara-Talk-Linux-viewer-x64** del workflow
[Linux viewer](../.github/workflows/linux.yml) (pestaña Actions del repo).

Requisito: `python3` 3.10 o más nuevo (viene en Ubuntu 22.04+, Debian 12+, Fedora 38+).
El bundle no trae Python: trae el código del visor y `websockets`, nada más.

Debian / Ubuntu:

```bash
sudo apt install ./nubara-talk_0.1.0_amd64.deb
```

AppImage (cualquier distro con glibc 2.35+):

```bash
chmod +x Nubara_Talk_0.1.0_amd64.AppImage
./Nubara_Talk_0.1.0_amd64.AppImage
```

## Conectar con el anfitrión

1. En el anfitrión, generá el enlace (ver [SETUP_LAN.md](SETUP_LAN.md)). Con Tailscale:
   `python -m src.ui.lan tailscale`.
2. Copiá el `data/lan/pair.json` del anfitrión a este equipo como:

   ```
   ~/.local/share/com.nubara-talk.app/data/lan/viewer.json
   ```

   ```bash
   mkdir -p ~/.local/share/com.nubara-talk.app/data/lan
   cp pair.json ~/.local/share/com.nubara-talk.app/data/lan/viewer.json
   chmod 600 ~/.local/share/com.nubara-talk.app/data/lan/viewer.json
   ```

3. Abrí Nubara Talk. Sin `viewer.json` la ventana muestra la ruta exacta donde copiarlo.

`viewer.json` es una credencial: quien lo tenga puede leer tus reuniones. No lo subas a
ningún lado.

El log del sidecar queda en `~/.local/share/com.nubara-talk.app/sidecar.log`.

## Compilar

En Ubuntu 22.04 o más nuevo, con Node 22 y Rust estable:

```bash
sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev build-essential file patchelf python3-pip
```

```bash
./scripts/build-linux-viewer.sh
```

Deja el `.deb` y el AppImage en `src-tauri/target/release/bundle/`.

Prueba de humo del paquete instalado (la misma que corre CI):

```bash
xvfb-run -a python3 scripts/linux-viewer-smoke.py "/usr/lib/Nubara Talk/sidecar" /usr/bin/nubara-talk
```

## Desde el código

`npm run dev` también funciona en Linux, pero arranca el sidecar completo
(`src.ui.server`), que necesita el venv con todas las dependencias. Sin `viewer.json`
abre como anfitrión y falla al grabar, porque no hay captura de audio del sistema.
