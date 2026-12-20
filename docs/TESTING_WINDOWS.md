# Probar en Windows

Cómo comprobar en Windows 10/11 x64 lo que en macOS no se puede probar: los permisos
con `icacls`, el firewall, la app instalada y el enlace LAN entre una Mac y un PC.
Hay tres niveles. Hacelos en orden: cada uno supone que el anterior pasó.

| Nivel | Qué prueba | Tiempo | Necesita |
|---|---|---|---|
| [1. Tests automáticos](#1-tests-automáticos) | Código del enlace LAN, `icacls` real, TLS en loopback | ~15 min la primera vez | Un PC con Windows |
| [2. GitHub Actions](#2-github-actions) | Instalador limpio, app empaquetada, enlace LAN en loopback | ~45 min, sin intervención | La rama subida a GitHub |
| [3. Prueba manual Mac ↔ Windows](#3-prueba-manual-mac--windows) | Red real, firewall, captura en vivo, reconexión | ~30 min | Una Mac y un PC en la misma red |

Configuración del enlace en sí: [SETUP_LAN.md](SETUP_LAN.md).

---

## 0. Llevar el código al PC

El PC necesita la misma versión del código que la Mac. Dos caminos:

**Con GitHub (recomendado).** En la Mac, commiteá y subí la rama:

```bash
git push -u origin fix/tap-frecuencia
```

En el PC:

```powershell
git clone https://github.com/NubaraApp/nubara-talk.git
cd nubara-talk
git checkout fix/tap-frecuencia
```

Si ya estaba clonado: `git fetch` y `git checkout fix/tap-frecuencia` + `git pull`.

**Sin GitHub.** Copiá la carpeta del proyecto **sin** `.venv`, `node_modules`,
`src-tauri/target`, `models` ni `data` (son de la Mac o pesan gigas):

```bash
cd ~/Documents
zip -r nubara-talk.zip nubara-talk -x 'nubara-talk/.venv/*' 'nubara-talk/node_modules/*' \
  'nubara-talk/src-tauri/target/*' 'nubara-talk/models/*' 'nubara-talk/data/*' 'nubara-talk/build/*'
```

Pasá el zip al PC y descomprimilo.

---

## 1. Tests automáticos

### 1.1 Requisitos

Instalá, una sola vez:

| Herramienta | Comando (PowerShell) | Comprobar |
|---|---|---|
| Python 3.12 x64 | `winget install Python.Python.3.12` | `py -3.12 --version` |
| Git | `winget install Git.Git` | `git --version` |
| OpenSSL | `winget install ShiningLight.OpenSSL.Light` | `openssl version` |

Para correr sólo los tests alcanza con eso. Para la app completa (`npm run dev`)
hacen falta además Node.js, Rust con el toolchain MSVC, Microsoft C++ Build Tools
("Desarrollo para el escritorio con C++") y WebView2; ver el README.

**OpenSSL en el PATH.** El instalador de winget no lo agrega. Para la sesión actual:

```powershell
$env:PATH = "C:\Program Files\OpenSSL-Win64\bin;$env:PATH"
```

Para dejarlo fijo: **Configuración > Sistema > Información > Configuración avanzada del
sistema > Variables de entorno > Path > Nuevo** y pegá esa carpeta. Abrí una terminal
nueva y comprobá `openssl version`.

Alternativa sin instalar nada: Git para Windows trae OpenSSL en
`C:\Program Files\Git\usr\bin` (es lo que usa el CI). Agregá esa carpeta al PATH igual
que arriba.

> Sin `openssl` los 20 tests de integración aparecen como `SKIPPED` y la prueba **no
> vale**: justo esos son los que corren `icacls` y TLS de verdad.

### 1.2 Preparar el entorno

Desde la carpeta del proyecto, en PowerShell:

```powershell
py -3.12 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

La segunda línea instala también todo `requirements.txt` (faster-whisper, torch,
etc.); tarda unos minutos y baja ~1 GB. Si vas a usar la app, `.\scripts\setup.ps1`
hace lo mismo más `npm ci`, y después falta sólo `pip install pytest`.

Si PowerShell bloquea los scripts:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### 1.3 Correr

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -v
```

`-X utf8` evita errores de codificación con los mensajes en español de la consola de
Windows. Variantes útiles:

```powershell
# Sólo los unitarios (no necesitan openssl ni abren puertos)
.\.venv\Scripts\python.exe -X utf8 -m pytest -m "not integration" -v

# Un test puntual
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_lan.py::TestCreatePairing -v

# Guardar la salida para mandarla
.\.venv\Scripts\python.exe -X utf8 -m pytest -v *> pytest-windows.txt
```

### 1.4 Resultado esperado

```
128 passed, 2 skipped
```

Los 2 `SKIPPED` son los de permisos POSIX (`test_permisos_solo_del_usuario` y
`test_restrict_posix`): no aplican en Windows y está bien que se salteen. Cualquier otro
`SKIPPED` significa que falta `openssl` (paso 1.1).

Qué cubre cada archivo:

| Archivo | Tests | Qué pasa en Windows |
|---|---|---|
| `tests/test_lan.py` | 41 | `create_pairing` corre `openssl` e `icacls` **reales** sobre una carpeta temporal. `TestRestrictWindows` simula `icacls` para probar los casos de error. |
| `tests/test_lan_integration.py` | 34 | Anfitrión y visor reales en `127.0.0.1` con TLS: lectura, eventos, pantalla, pedidos al LLM desde el visor, el modelo mirando la pantalla, escrituras bloqueadas, token y certificado falsos, reconexión, avisos de arranque. |

### 1.5 Comprobar los permisos a mano

Los tests usan carpetas temporales. Para ver la ACL real del enlace, generá uno en el
proyecto (usá tu IPv4; ver [SETUP_LAN.md §3](SETUP_LAN.md#3-averiguar-la-ipv4-del-anfitrión)):

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.ui.lan 192.168.1.20
```

```powershell
icacls data\lan
icacls data\lan\pair.json
icacls data\lan\key.pem
```

Correcto — una sola entrada, la tuya, con control total y sin `(I)` (heredada):

```
data\lan PC-ANA\ana:(OI)(CI)(F)
data\lan\pair.json PC-ANA\ana:(F)
```

Incorrecto — si aparece cualquiera de estas, avisá:

```
BUILTIN\Users:(I)(RX)
Everyone:(R)
NT AUTHORITY\Authenticated Users:(I)(M)
```

Si no vas a seguir con el nivel 3, borrá la carpeta: `Remove-Item -Recurse data\lan`.

### 1.6 Si algo falla

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `py : The term 'py' is not recognized` | Python sin el launcher | Reinstalá Python marcando "py launcher", o usá la ruta completa a `python.exe`. |
| 20 tests `SKIPPED: openssl no está en PATH` | Falta OpenSSL | Paso 1.1. Comprobá con `openssl version` en la **misma** terminal. |
| `UnicodeEncodeError` | Consola en cp1252 | Agregá `-X utf8` al comando. |
| `PermissionError` al borrar carpetas temporales | Antivirus o indexador con el archivo abierto | Volvé a correr. Si se repite, excluí `%TEMP%\pytest-of-*` del antivirus. |
| Diálogo del Firewall de Windows durante los tests | Python escucha en `127.0.0.1` | Podés cancelarlo: los tests sólo usan loopback. |
| `No se pudieron restringir los permisos de …` | `icacls` falló | Mandá la salida completa. Probá `icacls %TEMP%` para ver si `icacls` funciona. |
| `No se pudo saber el usuario de Windows…` | Falta `%USERNAME%` | Raro fuera de servicios; corré desde una sesión de usuario normal. |
| Falla otro test | — | Guardá la salida (`*> pytest-windows.txt`) y mandala. |

---

## 2. GitHub Actions

El workflow [`.github/workflows/windows.yml`](../.github/workflows/windows.yml) corre en
cada push a cualquier rama, en runners `windows-2022`:

1. **`build`**: compila el instalador NSIS x64 con Python embebido
   (`scripts/build-windows.ps1`) y lo sube como artefacto **Nubara-Talk-Windows-x64**.
2. **`test-installer`**: en otro runner limpio instala ese `.exe` en silencio y corre
   `scripts/test-windows-installer.ps1`, que:
   - genera un enlace LAN en `127.0.0.1` dentro de `%LOCALAPPDATA%\com.nubara-talk.app`
     (pasa por `openssl` e `icacls`);
   - abre la app instalada, fuera del checkout;
   - con `scripts/windows-smoke.py` carga las librerías de audio y Silero, se conecta
     al socket LAN, comprueba que la huella del certificado coincida, que el token
     empareje y que un pedido de captura desde el visor se rechace;
   - comprueba que la app creó la base en el directorio de datos.

### Cómo dispararlo

1. Commiteá y subí la rama (paso 0). El push dispara el workflow solo.
2. Para relanzarlo sin cambios: **Actions > Windows installer > Run workflow**, elegí
   la rama.
3. Seguilo en `https://github.com/NubaraApp/nubara-talk/actions`, o desde la terminal:

   ```bash
   gh run list --workflow windows.yml --branch fix/tap-frecuencia
   gh run watch
   ```

### Resultado esperado

Los dos jobs en verde. El último paso de `test-installer` imprime:

```
Packaged audio libraries, Silero, desktop sidecar and LAN TLS passed.
```

Si `test-installer` falla, el artefacto **windows-smoke-logs** trae `sidecar.log` de
la app instalada. Bajalo con `gh run download <id> -n windows-smoke-logs`.

> El workflow **no** corre `pytest`: prueba la app empaquetada, no la suite. Los tests
> del nivel 1 siguen haciendo falta.

### Probar el instalador en tu PC

En la ejecución verde, bajá **Nubara-Talk-Windows-x64**, descomprimí y ejecutá
`*-setup.exe`. Se instala para tu usuario, sin firma de código: Windows SmartScreen
avisa "Windows protegió su PC"; **Más información > Ejecutar de todas formas**. La
base, la configuración, el enlace LAN y `sidecar.log` quedan en
`%LOCALAPPDATA%\com.nubara-talk.app`.

---

## 3. Prueba manual Mac ↔ Windows

Prueba lo que ningún test automático cubre: dos equipos, red y firewall reales, la
captura en vivo. Hacé **las dos direcciones**: Windows como anfitrión es la que más
interesa, porque ejercita `icacls` y el firewall de Windows en la app de verdad.

### 3.1 Antes de empezar

- [ ] Los dos equipos con la **misma versión** del código (paso 0) o el instalador
      del mismo commit.
- [ ] Misma red, que no sea de invitados. En Windows, la red marcada como **Privada**
      (Configuración > Red e Internet > propiedades de la conexión).
- [ ] La IPv4 de cada equipo anotada ([SETUP_LAN.md §3](SETUP_LAN.md#3-averiguar-la-ipv4-del-anfitrión)).
- [ ] Desde cada equipo, `ping` a la IP del otro responde. Si el ping a Windows no
      responde, puede ser sólo el firewall bloqueando ICMP; seguí igual.

Carpeta de datos según cómo corra la app:

| Equipo | Desarrollo (`npm run dev`) | Instalada |
|---|---|---|
| Mac | `~/Documents/nubara-talk/data` | `~/Documents/nubara-talk/data` |
| Windows | `<proyecto>\data` | `%LOCALAPPDATA%\com.nubara-talk.app\data` |

### 3.2 Escenario A — Windows anfitrión, Mac visor

**En Windows:**

1. Generá el enlace con la IPv4 del PC:

   ```powershell
   .\.venv\Scripts\python.exe -X utf8 -m src.ui.lan 192.168.1.30
   ```

2. Si usás la app **instalada**, mové el enlace a su carpeta de datos:

   ```powershell
   $dest = "$env:LOCALAPPDATA\com.nubara-talk.app\data"
   New-Item -ItemType Directory -Force $dest | Out-Null
   Move-Item data\lan $dest
   icacls "$dest\lan"
   ```

   `Move-Item` conserva la ACL; el `icacls` final tiene que seguir mostrando sólo tu
   usuario (ver 1.5).

3. Abrí el puerto, en PowerShell **como administrador**:

   ```powershell
   New-NetFirewallRule -DisplayName "Nubara Talk LAN" -Direction Inbound -Protocol TCP `
     -LocalPort 8776 -Action Allow -Profile Private
   ```

4. Pasá `pair.json` a la Mac (pendrive, AirDrop desde el móvil, `scp`). **No** por
   chat ni nube: es una credencial.

**En la Mac:**

5. Guardalo como visor:

   ```bash
   mkdir -p ~/Documents/nubara-talk/data/lan
   mv ~/Downloads/pair.json ~/Documents/nubara-talk/data/lan/viewer.json
   chmod 600 ~/Documents/nubara-talk/data/lan/viewer.json
   ```

6. Comprobá el puerto y la huella antes de abrir la app:

   ```bash
   nc -vz 192.168.1.30 8776
   openssl s_client -connect 192.168.1.30:8776 </dev/null 2>/dev/null \
     | openssl x509 -outform der | shasum -a 256
   grep fingerprint ~/Documents/nubara-talk/data/lan/viewer.json
   ```

   `nc` tiene que decir `succeeded` (si no, el firewall de Windows o la app no
   escucha: abrí la app en Windows primero). Los dos hashes tienen que ser iguales.

**En los dos:**

7. Salí de la app desde la bandeja / barra de menús (cerrar con **X** no alcanza) y
   volvé a abrirla. Primero el anfitrión.

Seguí con la [lista de comprobación 3.4](#34-lista-de-comprobación).

### 3.3 Escenario B — Mac anfitrión, Windows visor

**En la Mac:**

1. ```bash
   cd ~/Documents/nubara-talk
   ./.venv/bin/python -m src.ui.lan 192.168.1.20
   ```
2. Pasá `data/lan/pair.json` al PC.
3. Al reabrir la app, aceptá el diálogo "¿Permitir conexiones entrantes?" del firewall
   de macOS.

**En Windows:**

4. Guardalo como visor y protegelo:

   ```powershell
   # Instalada; en desarrollo usá <proyecto>\data\lan
   $lan = "$env:LOCALAPPDATA\com.nubara-talk.app\data\lan"
   New-Item -ItemType Directory -Force $lan | Out-Null
   Move-Item "$env:USERPROFILE\Downloads\pair.json" "$lan\viewer.json"
   icacls $lan /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F"
   icacls "$lan\viewer.json" /inheritance:r /grant:r "${env:USERNAME}:F"
   ```

5. Comprobá el puerto:

   ```powershell
   Test-NetConnection 192.168.1.20 -Port 8776
   ```

   `TcpTestSucceeded : True`.

6. Reabrí las dos apps desde la bandeja, primero la Mac.

### 3.4 Lista de comprobación

Marcá cada punto en los dos escenarios. "Anfitrión" y "visor" según el escenario.

| # | Acción | Resultado esperado | A | B |
|---|---|---|---|---|
| 1 | Abrir la app en el anfitrión | Log (`sidecar.log` o terminal): `Compartiendo reuniones en wss://IP:8776` | ☐ | ☐ |
| 2 | Abrir la app en el visor | Barra: "Conectando al anfitrión LAN…" y en segundos "visor LAN conectado" | ☐ | ☐ |
| 3 | Mirar la lista de reuniones del visor | Las mismas reuniones que el anfitrión | ☐ | ☐ |
| 4 | Abrir una reunión vieja en el visor | Transcripción, traducciones y respuestas guardadas | ☐ | ☐ |
| 5 | Buscar una palabra en el visor | Resultados de la base del anfitrión | ☐ | ☐ |
| 6 | Iniciar captura en el anfitrión y hablar / poner audio | El visor salta a la reunión, muestra "grabando en anfitrión LAN" y los segmentos llegan en vivo, parciales incluidos | ☐ | ☐ |
| 7 | Pedir una respuesta al LLM en el anfitrión | Aparece en el visor al guardarse | ☐ | ☐ |
| 8 | En el visor, buscar botones de capturar, preguntar o resumir | No están o no hacen nada; los atajos (⌘/Ctrl+Enter, ⌘/Ctrl+K) no responden | ☐ | ☐ |
| 9 | Cortar la WiFi del visor 10 s y volver | "Buscando el anfitrión LAN…" y vuelve solo a "visor LAN conectado"; la transcripción se completa | ☐ | ☐ |
| 10 | Cerrar la app del anfitrión con **Salir** y reabrirla | El visor busca y reconecta solo | ☐ | ☐ |
| 11 | Detener la captura en el anfitrión | El visor deja de mostrar "grabando" | ☐ | ☐ |
| 12 | Regenerar el enlace en el anfitrión **sin** copiarlo, reiniciar el anfitrión | Visor: "El anfitrión rechazó el archivo de enlace." | ☐ | ☐ |
| 13 | Volver a copiar el `pair.json` nuevo y reiniciar el visor | Conecta de nuevo | ☐ | ☐ |
| 14 | Editar `viewer.json` y cambiar `wss` por `ws`; reiniciar el visor | La app abre y muestra "viewer.json: la URL debe ser wss://IP:puerto." | ☐ | ☐ |
| 15 | En `pair.json` del anfitrión poner una IP que no sea suya; reiniciar | La app abre normal y avisa "No se pudo compartir por LAN: could not bind…" | ☐ | ☐ |
| 16 | Sólo Windows anfitrión: `icacls` sobre la carpeta `lan` de la app | Sólo tu usuario, sin `(I)` | ☐ | — |

Tras los puntos 14 y 15, regenerá y recopiá el enlace para dejarlo sano.

### 3.5 Limpiar

En el visor, borrá `data/lan/viewer.json`. En el anfitrión, `data/lan/` entera. Reiniciá
las dos apps: vuelven al modo independiente. En Windows, si abriste el puerto:

```powershell
Remove-NetFirewallRule -DisplayName "Nubara Talk LAN"
```

---

## 4. Qué reportar

Si algo no da lo esperado, mandá:

1. Nivel y paso (por ejemplo "3.4, punto 9, escenario A").
2. Versión de Windows (`winver`) y si la app es de desarrollo o instalada (y de qué
   ejecución de Actions).
3. Lo que viste: el texto exacto de la barra de estado o del aviso, mejor con captura.
4. Los logs:
   - Tests: `pytest-windows.txt` (paso 1.3).
   - App instalada: `%LOCALAPPDATA%\com.nubara-talk.app\sidecar.log`.
   - App de desarrollo: la salida de la terminal de `npm run dev`.
   - Permisos: la salida de `icacls` sobre la carpeta `lan`.

**No** mandes `pair.json`, `viewer.json` ni `key.pem`: son credenciales. Si hace falta
mostrar uno, reemplazá el `token` por `xxx`.
