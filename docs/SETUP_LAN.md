# Setup del enlace LAN

El enlace LAN deja que un segundo equipo, el **visor**, vea en vivo las reuniones que
captura otro equipo, el **anfitrión**. Es opcional: sin archivos de enlace la app
funciona como siempre, sólo en `127.0.0.1`. Diseño y motivos en
[ADR-049](DECISIONS.md).

| | Anfitrión | Visor |
|---|---|---|
| Captura, transcribe y traduce | Sí | No |
| Guarda la base | Sí | No: lee la del anfitrión |
| Pide respuestas al LLM o resúmenes | Sí | Sí: las procesa el LLM del anfitrión |
| Graba, comparte la pantalla, cambia modelos o claves | Sí | No |
| Ve reuniones, transcripciones, traducciones y respuestas | Sí | Sí, en vivo |
| Archivo de enlace | `data/lan/pair.json` | `data/lan/viewer.json` |

Un visor se conecta a un solo anfitrión. Un anfitrión acepta varios visores con el
mismo archivo.

## 1. Requisitos

**Los dos equipos:**
- Nubara Talk instalada o el proyecto con su `.venv` (`./scripts/setup.sh` en macOS,
  `.\scripts\setup.ps1` en Windows).
- Misma red privada (la misma WiFi o LAN). Redes de invitados o con "aislamiento de
  clientes" bloquean el tráfico entre equipos: ahí el enlace no funciona.

**Sólo el anfitrión:**
- Una IPv4 privada (`10.x.x.x`, `172.16–31.x.x` o `192.168.x.x`). Conviene fijarla con
  una reserva DHCP en el router: si cambia, hay que regenerar el enlace (paso 7).
- `openssl` en `PATH` para generar el certificado. macOS lo trae. En Windows instalalo
  (por ejemplo `winget install ShiningLight.OpenSSL.Light`) y agregá su carpeta `bin`
  al `PATH`. Comprobalo con `openssl version`.
- Un puerto TCP libre. Por defecto **8776**. No puede ser el 8775, que es el de la
  ventana local.

## 2. Dónde vive la carpeta `data/`

Todas las rutas de esta guía son relativas a la carpeta de datos de la app:

| Cómo corre la app | Carpeta de datos |
|---|---|
| Desarrollo (`npm run dev`) o build de macOS | la raíz del proyecto (`~/Documents/nubara-talk`) |
| macOS con `NUBARA_ROOT` definido | el valor de `NUBARA_ROOT` |
| Instalador de Windows | `%LOCALAPPDATA%\com.nubara-talk.app` |
| `.deb` de Linux | `~/.local/share/com.nubara-talk.app` |
| Linux desde el código (`npm run dev`) | la raíz del proyecto |

**Linux** puede ser anfitrión o visor, igual que macOS y Windows (ADR-053). Como
anfitrión, compartir la pantalla necesita una sesión X11: en Wayland el botón avisa que no
puede.

## 3. Averiguar la IPv4 del anfitrión

macOS:

```bash
ipconfig getifaddr en0
```

(`en0` suele ser la WiFi; con cable puede ser `en1`. `ifconfig | grep "inet "` las lista todas.)

Windows (PowerShell):

```powershell
Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp,Manual | Select-Object InterfaceAlias, IPAddress
```

Linux:

```bash
ip -4 -brief addr
```

**Con Tailscale** (equipos en redes distintas, ver [Enlace por Tailscale](#enlace-por-tailscale)):

```bash
tailscale ip -4
```

## 4. Generar el enlace en el anfitrión

Desde la raíz del proyecto, con la IPv4 del paso anterior.

macOS:

```bash
./.venv/bin/python -m src.ui.lan 192.168.1.20
```

Windows:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.ui.lan 192.168.1.20
```

Con Tailscale, en lugar de la IP podés pasar `tailscale` y el comando la lee solo:

```bash
./.venv/bin/python -m src.ui.lan tailscale
```

Otro puerto: agregá `--port 9000` (entre 1024 y 65535, distinto de 8775).

El comando crea en `data/lan/`:

| Archivo | Qué es | Sale del anfitrión |
|---|---|---|
| `key.pem` | Clave privada del certificado TLS | **Nunca** |
| `cert.pem` | Certificado autofirmado, válido 10 años | No hace falta |
| `pair.json` | URL `wss://IP:puerto`, huella SHA-256 del certificado y token | Sí, al visor |

Los tres quedan legibles sólo para tu usuario: permisos `700`/`600` en macOS y ACL con
`icacls` en Windows. Volver a correr el comando conserva el certificado y genera un
token nuevo: los visores con el archivo viejo dejan de entrar.

**Instalador de Windows como anfitrión:** el comando escribe en el `data/lan` del
proyecto. Mové esa carpeta a `%LOCALAPPDATA%\com.nubara-talk.app\data\lan`.

## 5. Copiar el archivo al visor

Copiá **sólo** `pair.json` del anfitrión a la carpeta de datos del visor como
`data/lan/viewer.json`. Por ejemplo, con SSH:

```bash
mkdir -p data/lan
scp anfitrion.local:Documents/nubara-talk/data/lan/pair.json data/lan/viewer.json
chmod 600 data/lan/viewer.json
```

En Windows, después de copiarlo:

```powershell
icacls data\lan\viewer.json /inheritance:r /grant:r "$env:USERNAME`:F"
```

> **El archivo es una credencial.** Quien lo tenga y llegue a la IP del anfitrión puede
> leer todas las reuniones guardadas. No lo mandes por chat ni lo subas a la nube;
> usá un pendrive, AirDrop o `scp`. `data/` está en `.gitignore`.

Un equipo con `viewer.json` es sólo visor: no captura ni carga modelos, aunque también
tenga un `pair.json`.

## 6. Abrir el puerto en el anfitrión

**macOS.** La primera vez que el sidecar escucha en la red aparece el diálogo
"¿Permitir conexiones entrantes?": aceptalo. Si el firewall está en "Bloquear todas
las conexiones entrantes" no aparece: desactivá esa opción en **Configuración del
Sistema > Red > Firewall > Opciones**. Si recompilás la app (firma ad-hoc), el permiso
puede volver a pedirse.

**Windows** (PowerShell como administrador), sólo para redes privadas:

```powershell
New-NetFirewallRule -DisplayName "Nubara Talk LAN" -Direction Inbound -Protocol TCP `
  -LocalPort 8776 -Action Allow -Profile Private
```

Comprobá que la red esté marcada como **Privada** en Configuración > Red e Internet;
en una red Pública la regla no aplica, y está bien que así sea.

## 7. Arrancar y comprobar

1. Salí de las dos apps desde la bandeja o la barra de menús (cerrar la ventana con
   **X** no alcanza: el sidecar sigue vivo) y volvé a abrirlas.
2. En el anfitrión, `sidecar.log` (o la terminal en desarrollo) dice
   `Compartiendo reuniones en wss://192.168.1.20:8776`.
3. En el visor, la barra de estado pasa de "Conectando al anfitrión LAN…" a
   "visor LAN conectado".
4. Iniciá una captura en el anfitrión. El visor salta solo a la reunión y muestra
   "grabando en anfitrión LAN".

Desde el visor se puede comprobar que el puerto responde y que el certificado es el
del archivo:

```bash
nc -vz 192.168.1.20 8776
openssl s_client -connect 192.168.1.20:8776 </dev/null 2>/dev/null \
  | openssl x509 -outform der | shasum -a 256
```

El hash tiene que ser igual al `fingerprint` de `viewer.json`.

## 8. Problemas frecuentes

| Dónde aparece | Mensaje | Causa y solución |
|---|---|---|
| Visor | "Buscando el anfitrión LAN…" sin parar | El anfitrión está apagado, sin enlace, en otra red o con el firewall cerrado. Revisá los pasos 6 y 7 y probá `nc -vz`. |
| Visor | "El certificado LAN no coincide con el archivo de enlace." | Se borró y regeneró `cert.pem`, o en esa IP responde otro equipo. Volvé a copiar `pair.json`. Si no regeneraste nada, desconfiá de la red. |
| Visor | "El anfitrión rechazó el archivo de enlace." | El token cambió: se regeneró el enlace. Volvé a copiar `pair.json`. |
| Visor | "viewer.json: la URL debe ser wss://IP:puerto." u otro error de `viewer.json` | El archivo está roto, incompleto o es otro. Volvé a copiarlo sin editarlo. |
| Anfitrión | Aviso "No se pudo compartir por LAN: could not bind…" | La IP de `pair.json` ya no es de este equipo (cambió por DHCP) o el puerto está ocupado. Regenerá el enlace con la IP actual y recopiálo. |
| Anfitrión | "Usa la IPv4 privada del anfitrión." | Pasaste una IP pública, `0.0.0.0` o IPv6. |
| Anfitrión | "Instala OpenSSL y agrégalo a PATH en el anfitrión." | Falta `openssl` (paso 1). |
| Anfitrión | "No se pudieron restringir los permisos de …" | `icacls` falló en Windows. Corré el comando desde una cuenta con permisos sobre la carpeta. |

## Enlace por Tailscale

Para equipos en redes distintas (casa y oficina, por ejemplo) sin abrir puertos en el
router ni pasar por un servidor en la nube. Tailscale arma una red privada cifrada
(WireGuard) entre tus equipos; el enlace corre por encima igual que en una LAN, con el
mismo certificado fijado y el mismo token.

1. Instalá Tailscale en los dos equipos y entrá con la misma cuenta:
   - macOS: App Store o `brew install --cask tailscale`
   - Windows: `winget install Tailscale.Tailscale`
   - Linux: `curl -fsSL https://tailscale.com/install.sh | sh` y `sudo tailscale up`
2. Comprobá que se ven: `tailscale ping <nombre-del-otro-equipo>`.
3. En el anfitrión: `python -m src.ui.lan tailscale` (o con la IP `100.x.y.z` a mano).
4. Copiá `pair.json` al visor como `viewer.json` (paso 5) y reiniciá las dos apps.

Se aceptan IPs del rango `100.64.0.0/10`, el que usa Tailscale. Sólo son alcanzables desde
tu tailnet, nunca desde internet. La IP de Tailscale de un equipo no cambia aunque cambie
de red, así que el enlace no se rompe por DHCP como pasa en la LAN.

**Firewall:** en macOS vale el mismo diálogo del paso 6. En Windows la regla del paso 6
sólo aplica a redes privadas, y la interfaz de Tailscale puede quedar como pública. En vez
de abrir el puerto en redes públicas, abrilo sólo en la interfaz de Tailscale (PowerShell
como administrador):

```powershell
New-NetFirewallRule -DisplayName "Nubara Talk Tailscale" -Direction Inbound -Protocol TCP `
  -LocalPort 8776 -Action Allow -InterfaceAlias Tailscale
```

**ACL de Tailscale (opcional):** si compartís la tailnet con otras personas, limitá el
puerto 8776 del anfitrión a tus equipos en las ACL de la consola de Tailscale.

## Pedir respuestas desde el visor

El visor tiene los mismos botones de respuesta que el anfitrión: **Responder al
último**, las acciones sobre cada frase (Responder, Traducir, Explicar, Resumir), la
barra de preguntas y **Resumen**. El pedido viaja al anfitrión, lo contesta **el modelo
del anfitrión** (por ejemplo, ollama en la Mac) y la respuesta se escribe en vivo en las
dos ventanas. Sirve para usar un equipo liviano como visor y dejar el trabajo pesado en
el más potente. Ver ADR-054.

- El desplegable de modelo del visor elige entre los modelos configurados en el
  anfitrión; las claves de API nunca salen del anfitrión.
- La ampliación automática la pide sólo la ventana que hizo la pregunta.
- Los pedidos hacen fila con los del anfitrión, de a uno. Un visor puede tener hasta 8
  en fila; más se rechazan con un aviso.
- Las instrucciones de la reunión las pone el anfitrión: el visor no las ve ni las edita.

## Que el modelo mire la pantalla

El botón **Explicar pantalla** le pasa al modelo del anfitrión una captura de su pantalla
junto con lo último que se dijo. Si escribiste algo en la barra de preguntas, va como
pregunta ("¿qué número está resaltado?"). Si no, y en la pantalla hay un ejercicio de
código (un challenge de entrevista técnica, un editor con la función a medio escribir),
lo resuelve; si no hay código, explica qué se ve y qué convendría decir o hacer.
Ver ADR-055 y ADR-056.

Contesta en dos tiempos, como **Responder**:

1. **Corta** (`pantalla`, sin razonar, ~15-20 s con gemma4): problema, idea en dos o tres
   frases para decir en voz alta, código completo en el lenguaje del editor y
   complejidad. Es para tener algo que decir ya.
2. **Larga** (`pantalla_ampliar`, con `ollama-razonando`, ~50 s): sale sola apenas
   termina la corta, con una captura nueva. Revisa la corta contra el enunciado y la
   desarrolla: explicación paso a paso, código final corregido, casos borde, pruebas,
   complejidad y preguntas que puede hacer el entrevistador. Se apaga con la opción de
   ampliar sola; también queda el botón **Ampliar** en la tarjeta.

En el cuadro de instrucciones podés fijar el lenguaje ("contestá en TypeScript").

- **Desde el visor** funciona sólo mientras el anfitrión comparte la pantalla; si no, el
  botón avisa qué falta. Aparece con una reunión abierta. El visor
  manda el pedido y la Mac captura, consulta a su modelo y devuelve la respuesta a las
  dos ventanas. El PC del visor no necesita un modelo propio.
- **Sólo modelos locales con visión.** La captura nunca sale del anfitrión: se le manda a
  un modelo local que vea imágenes (gemma4, qwen2.5vl o llava en ollama). Con un modelo
  remoto o una CLI no se manda, y la app avisa qué bajar en Ajustes ▸ Modelos.
- **La captura no se guarda.** Queda la respuesta, como cualquier otra.
- **macOS:** usa el mismo permiso de **Grabación de pantalla y audio** que compartir la
  pantalla.

## Elegir qué pantalla se usa

El botón **Pantalla: …** del anfitrión, arriba a la derecha, muestra los monitores y las
ventanas abiertas con una miniatura. Se puede elegir antes de empezar la reunión, y vale
para **Explicar pantalla** y para **Compartir pantalla**. Ver ADR-058.

- El monitor elegido se recuerda al reiniciar la app; una ventana, no.
- Una ventana se captura entera aunque otra la tape. Sólo en macOS: en Windows y Linux se
  eligen monitores.
- Una ventana de navegador aparece con el título de su pestaña activa y se captura la que
  esté al frente. Para fijar una pestaña, separala en su propia ventana.
- Si la ventana se cierra o el monitor se desconecta, la app avisa y pide elegir de nuevo.

## Compartir la pantalla

El anfitrión puede mandar su pantalla al visor: una o dos imágenes por segundo, sólo
cuando cambia. Sirve para seguir slides, documentos o código; no es video.

1. Con el enlace activo, el anfitrión muestra el botón **Compartir pantalla** arriba a
   la derecha. Al apretarlo pasa a **Dejar de compartir**.
2. En el visor aparece solo un panel flotante **Pantalla del anfitrión**. **Ampliar** lo
   lleva casi a pantalla completa; **Cerrar** lo oculta y el botón **Pantalla del
   anfitrión** de la barra lo vuelve a abrir.
3. El indicador del panel dice "en vivo" o "hace N s". Con la pantalla quieta es normal
   que suba hasta ~10 s: sólo se reenvía cuando cambia.

**macOS:** la primera vez pide permiso de **Grabación de pantalla y audio** (el mismo del
audio del sistema). Si lo negaste, actívalo en Configuración del Sistema > Privacidad y
seguridad > Grabación de pantalla y audio y reinicia la app. Sin permiso, la app avisa en
vez de mandar una pantalla vacía.

**Linux:** funciona en sesiones X11. En Wayland (lo normal en Ubuntu y Fedora) la app
avisa que no puede: cerrá sesión y entrá con "Ubuntu en Xorg" o el equivalente X11 de tu
escritorio. Ver ADR-053.

Se comparte lo elegido en **Pantalla: …** (si no, el monitor principal). El visor no puede prender la captura: sólo el
anfitrión. Al cerrar la app del anfitrión se deja de compartir.

## 9. Revocar o desactivar

- **Echar a todos los visores:** regenerá el enlace (paso 4) y reiniciá el anfitrión.
  El token viejo deja de servir; copiá el nuevo sólo a los visores que deban seguir.
- **Cambiar también el certificado** (por ejemplo si se filtró `key.pem`): borrá
  `data/lan/cert.pem` y `data/lan/key.pem` antes de regenerar.
- **Volver al modo independiente:** borrá `data/lan/pair.json` en el anfitrión o
  `data/lan/viewer.json` en el visor y reiniciá esa app. Si abriste el puerto en
  Windows: `Remove-NetFirewallRule -DisplayName "Nubara Talk LAN"`.

## 10. Qué garantiza y qué no

- El tráfico va cifrado con TLS y el visor fija el certificado: un equipo en el medio
  no puede leer la reunión ni robar el token.
- El visor sólo puede pedir `sessions`, `transcript`, `answers`, `search`, `ask` y
  `resumen`. Cualquier otro pedido (grabar, compartir la pantalla, modelos, claves)
  cierra la conexión, y el anfitrión lo comprueba por su cuenta.
- El visor recibe el catálogo de plantillas para armar los botones, pero no la
  configuración de modelos, claves ni estados internos.
- Quien tenga `viewer.json` puede hacer que el LLM del anfitrión conteste, lo que con un
  modelo de API gasta crédito de esa cuenta.
- El visor puede pedir que el modelo mire la pantalla del anfitrión sólo mientras el
  anfitrión la comparte. Esa captura va únicamente a un modelo local. Que el pedido
  viene del visor lo decide el socket, no el mensaje.
- **No** protege contra quien tenga `viewer.json` o acceso a tu usuario en el
  anfitrión. Tampoco limita cuántos visores usan el mismo archivo.

## 11. Tests

```bash
./.venv/bin/python -m pip install -r requirements-dev.txt
./.venv/bin/python -m pytest tests/test_lan.py tests/test_lan_integration.py
```

- `tests/test_lan.py`: generación del enlace, validación de `viewer.json`/`pair.json`
  y permisos (los de Windows se prueban sin correr `icacls`).
- `tests/test_lan_integration.py` (marca `integration`): levanta anfitrión y visor
  reales en `127.0.0.1` con TLS y prueba lectura, eventos compartidos, escrituras
  bloqueadas, token y certificado incorrectos, reconexión y los avisos de arranque.
  Necesita `openssl` en `PATH`; sin él se saltean. Para correr sólo los unitarios:
  `pytest -m "not integration"`.

Los tests corren con el directorio de trabajo en una carpeta temporal: no tocan el
`data/` del proyecto ni abren puertos fuera de loopback.

En Windows y entre dos equipos reales: [TESTING_WINDOWS.md](TESTING_WINDOWS.md).
