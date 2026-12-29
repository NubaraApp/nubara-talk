# nubara-talk

App de escritorio para macOS y Windows que captura, transcribe y traduce reuniones **en local**.
Sin API de pago, sin telemetría, sin red.

## Qué hace

- Captura **micrófono** y **audio del sistema** en dos pistas separadas y simultáneas.
- Transcribe ambas en vivo, localmente.
- Traduce los diálogos localmente.
- Permite seleccionar un fragmento y pedirle a un LLM —invocado **por CLI**, no por
  API HTTP— que redacte una respuesta usando prompts preconfigurados.

Caso de uso: reuniones en inglés donde necesitás entender y responder.

## Por qué dos pistas

No hay diarización de hablantes. No hace falta: `mic` sos vos, `sys` son los demás.
Ver [docs/DECISIONS.md](docs/DECISIONS.md).

Ver [docs/PLAN.md](docs/PLAN.md) para el estado de cada fase.

## Requisitos

- macOS 14.4+ en Apple Silicon (probado en M5 Pro / macOS 26.6)
- Python 3.12
- Command Line Tools (`xcode-select --install`), para compilar el helper de captura

Nada de drivers ni de dispositivos nuevos: la app graba del micrófono y de la salida que
la Mac ya tiene puestos, sin tocar la configuración de audio. Ver ADR-042.

## Setup

```bash
./scripts/setup.sh
```

Detalles, permisos y el camino viejo de BlackHole en [docs/SETUP_AUDIO.md](docs/SETUP_AUDIO.md).

## Correr el spike F0

```bash
source .venv/bin/activate
python -m src.spikes.f0_capture --seconds 20
```

Poné música sonando **y** hablá al micrófono mientras corre. El script imprime un
veredicto PASA/FALLA y escribe `data/f0/mic.wav` y `data/f0/sys.wav`.

## Correr el spike F1

```bash
source .venv/bin/activate
python -m src.spikes.f1_transcribe --seconds 60
```

Transcribe las dos pistas en vivo y las guarda en `data/nubara.sqlite`. `*` marca turno
cerrado; las líneas sin marca son parciales. La primera corrida descarga el modelo
(~1.6 GB) y tarda unos 30 s de más.

Idioma por pista con `--lang-mic` y `--lang-sys`, o `auto` para detectarlo:

```bash
python -m src.spikes.f1_transcribe --lang-mic es --lang-sys en
```

## Resumir una reunión (F6)

Al terminar, el botón **Resumen** de la ventana manda la conversación entera al LLM y
devuelve un resumen con temas, decisiones, tareas, preguntas abiertas y datos. Queda
guardado con las demás respuestas, así que vuelve solo al reabrir la sesión.

De paso le pone nombre a la reunión: en la lista de sesiones, en vez de `Hoy 17:12`,
queda `Arquitectura técnica y roles para nueva aplicación`, con la hora abajo.

Sin abrir la ventana:

```bash
python -m src.spikes.f6_resumen                    # la sesión más larga de la base
python -m src.spikes.f6_resumen --sesion <id>
python -m src.spikes.f6_resumen --solo-material    # qué se le mandaría, sin llamar al LLM
```

## La ventana

Abre en la lista de reuniones, agrupadas por día y con el título que les puso el
resumen. Un clic abre una; `‹ Reuniones` arriba a la izquierda vuelve a la lista;
**Nueva reunión** arranca a grabar. Si se vuelve a la lista con el micrófono abierto,
una franja roja arriba dice cuál es la reunión que está grabando.

Adentro de una reunión, al pie de la transcripción hay una barra con dos formas de
pedirle algo al LLM:

- **Las recetas.** Los botones de siempre —responder, traducir, explicar, resumir—
  corriendo sobre las frases elegidas. `Todas las recetas` abre el catálogo completo,
  con lo que hace cada una y el resumen de la reunión entera.
- **El campo de preguntas.** Cualquier cosa que ninguna receta cubra, escrita a mano
  (`⌘K` deja el cursor ahí). Con frases elegidas, pregunta sobre ellas; sin nada
  elegido, sobre la reunión. Lo elegido se ve como un adjunto y se saca de un clic.

Cada respuesta del panel lleva su etiqueta —Respuesta, Ampliación, Traducción,
Explicación, Resumen, Pregunta—, y con dos familias o más aparece arriba una fila para
filtrar por una. La etiqueta la declara cada plantilla en `config/prompts.yaml`.

### Idiomas

`Ajustes ▸ Idiomas` fija los dos de una: **detectar solos** (lo que viene por defecto),
`ellos inglés · vos español`, los dos en un mismo idioma, o `elegir uno por uno…` para
las combinaciones raras.

Con **detectar solos**, Whisper detecta el idioma de cada pista por su cuenta y la app lo
fija apenas dos frases largas seguidas coinciden. Desde ahí la reunión entera va con ese
idioma: detectar en cada frase suelta hace que una interjección corta salga transcrita en
otro idioma. Lo que quedó fijado se lee bajo el desplegable —`Detectado: ellos inglés ·
vos español`—, y al fijarse arrastra a lo demás: el subtitulado en vivo pasa a traducir a
tu idioma y el LLM te contesta en él.

## Abrir la app (F5)

```bash
npm install
npx tauri dev
```

La ventana lanza el sidecar de Python sola. Si preferís verla en el navegador, sin Tauri:

```bash
PYTHONPATH=. .venv/bin/python -m src.ui.server
python3 -m http.server 8080 --directory src/ui/web  # abrir http://127.0.0.1:8080
```

Hace falta servirla por HTTP: el frontend usa módulos ES y el navegador no los carga
desde `file://`. Tauri la sirve solo.

El sidecar escucha sólo en `127.0.0.1:8775`. No es alcanzable desde otra máquina.

## Traducción local (F3)

La primera vez hay que convertir el modelo (baja ~2.5 GB y deja 621 MB en disco):

```bash
.venv/bin/ct2-transformers-converter --model facebook/nllb-200-distilled-600M \
  --output_dir models/nllb-200-distilled-600M-ct2 --quantization int8 \
  --copy_files tokenizer.json tokenizer_config.json special_tokens_map.json \
  sentencepiece.bpe.model
```

Traducir la última sesión de la base y medir la latencia:

```bash
python -m src.spikes.f3_translate
```

Traducir en vivo mientras se captura:

```bash
python -m src.spikes.f1_transcribe --seconds 60 --traducir es
```

## Pedirle algo al LLM (F2)

```bash
python -m src.spikes.f2_respond --list-prompts
```

```bash
python -m src.spikes.f2_respond --prompt responder --turns 3
```

Toma los últimos segmentos de la sesión, arma el prompt con una plantilla de
`config/prompts.yaml` y se lo manda al modelo. `--dry-run` muestra el prompt sin invocar
nada.

### Qué modelo contesta

El catálogo vive en `config/modelos.yaml` y se edita desde la ventana, en
**Ajustes ▸ Modelos**. Cada modelo tiene un tipo:

| Tipo | Para qué | Qué hace falta |
| --- | --- | --- |
| `cli` | Una CLI que ya tengas autenticada (`claude -p`, `codex`, …) | El binario en el PATH |
| `ollama` | Modelos locales por el demonio de ollama | Ollama corriendo; la app baja el modelo |
| `openai` | Cualquier servidor con la API de OpenAI: LM Studio, llama.cpp, vLLM, OpenAI, Groq, OpenRouter, DeepSeek, Mistral | La dirección y, si es remoto, la clave |
| `anthropic` | La API de mensajes de Anthropic | La clave |

El panel muestra el estado real de cada uno —instalado, servidor apagado, modelo sin
bajar, falta la clave— y desde ahí se baja el modelo, se lo precarga en memoria, se lo
prueba y se agrega otro desde un preajuste. Se usa el primero de la lista que esté listo,
y arranca por uno local: el fragmento de la reunión no sale de la máquina. El desplegable
de la barra dice `local` o `remoto` antes de mandar nada. Ver ADR-044.

**No hay ninguna clave de API en el repo.** Las claves se guardan en
`~/.config/nubara-talk/claves.json` con permisos 0600, o se toman de la variable de
entorno que declare el modelo (`OPENAI_API_KEY` y compañía) si ya está exportada.

## Estado

**Las seis fases cerradas.** La captura nativa es el único camino de la app y funciona
lanzándola desde `/Applications`: ver `docs/SETUP_AUDIO.md`. BlackHole quedó sólo para los
spikes de terminal.

## Windows y grabación en segundo plano

En Windows 10/11 x64, instala Python 3.12 x64, Node.js, Rust con el toolchain MSVC,
Microsoft C++ Build Tools con el componente de desarrollo para escritorio, y WebView2.
Abre PowerShell en el proyecto y ejecuta:

```powershell
.\scripts\setup.ps1
npm run dev
```

Windows usa el micrófono predeterminado y WASAPI loopback para capturar la salida
predeterminada. La transcripción usa faster-whisper en CPU y descarga el modelo
la primera vez. Para capturar en Windows, habilita el acceso de las aplicaciones
de escritorio al micrófono en Configuración. Si cambias la salida de audio,
reinicia la captura.

### Instalar el ejecutable de GitHub Actions

En **Actions → Windows installer**, abre una ejecución con ambos jobs en verde.
Descarga el artefacto **Nubara-Talk-Windows-x64**, extrae el ZIP y ejecuta
el archivo `*-setup.exe`. El instalador de prueba se instala para el usuario
actual e incluye Python y las dependencias. WebView2 se instala si hace falta.
Whisper descarga el modelo en la primera captura. El instalador de CI se genera
sin firma de código.

Para construir el mismo instalador desde Windows con los prerrequisitos de
desarrollo, ejecuta `./scripts/build-windows.ps1` en PowerShell 7.3 o posterior. El EXE queda en
`src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/`.

### Pruebas

El job `test-installer` ejecuta el instalador silencioso en otro runner, abre la
aplicación desde fuera del checkout, carga Silero con datos sintéticos y consulta
el WebSocket local para verificar que arranquen la base y el catálogo. También
valida el certificado y los permisos de solo lectura del enlace LAN en loopback.

1. En el PC de Windows, reproduce audio y habla por el micrófono durante una
   captura. Comprueba que aparezcan segmentos de ambas pistas.
2. Cierra la ventana con **X**, sigue hablando y vuelve a abrirla desde la
   bandeja. Comprueba que aparezcan los segmentos del intervalo en segundo plano.
3. Empareja el Mac y Windows. Comprueba que lleguen segmentos al visor.
   Desconecta y reconecta la red y comprueba que se recupere la sesión.
4. Usa **Salir de Nubara Talk** en la bandeja del anfitrión y comprueba que
   se cierre la captura.

En Windows, la instalación guarda la base, la configuración, el enlace LAN y
`sidecar.log` bajo `%LOCALAPPDATA%\com.nubara-talk.app`. Con la versión de
desarrollo siguen estando bajo la carpeta del proyecto.

Cerrar la ventana con **X** la oculta y mantiene activa la captura. Usa **Abrir
Nubara Talk** en el icono de la bandeja de Windows o de la barra de menús de macOS
para volver. **Salir de Nubara Talk** termina la app y su captura. La suspensión
del equipo interrumpe la captura. Para evitar que se detenga por silencio,
selecciona **Nunca** en el ajuste de inactividad.

## Ver reuniones en vivo por la LAN

Elige como anfitrión el equipo donde suena la reunión. Solo ese equipo captura,
transcribe y guarda. El visor consulta las reuniones, transcripciones, traducciones
y respuestas guardadas del anfitrión, y puede pedirle respuestas y resúmenes: los
contesta el modelo del anfitrión y se ven en las dos ventanas. Los parciales y finales llegan por WebSocket
cifrado tan pronto como el anfitrión los genera. Si el enlace se cae, el visor
reconecta y recupera la transcripción persistida. El tiempo de inferencia depende
del equipo que captura. Las notas y demás áreas locales se guardan por equipo.

Guía completa —requisitos, firewall, verificación, errores frecuentes y cómo revocar
el acceso— en [docs/SETUP_LAN.md](docs/SETUP_LAN.md). Cómo probarlo entre una Mac y
un PC con Windows: [docs/TESTING_WINDOWS.md](docs/TESTING_WINDOWS.md#3-prueba-manual-mac--windows).

El anfitrión también puede compartir su pantalla con el visor (una o dos imágenes por
segundo, sólo cuando cambia): botón **Compartir pantalla**. Ver
[docs/SETUP_LAN.md](docs/SETUP_LAN.md#compartir-la-pantalla). Con **Explicar pantalla**,
el modelo local del anfitrión mira la pantalla y lo último que se dijo, y contesta en las
dos ventanas; la captura no sale del anfitrión. El botón **Pantalla: …** elige qué monitor
o ventana se usa, también antes de empezar la reunión. Ver
[docs/SETUP_LAN.md](docs/SETUP_LAN.md#que-el-modelo-mire-la-pantalla).

¿Equipos en redes distintas? Instala Tailscale en los dos y usa la IP `100.x.y.z` del
anfitrión, o pasa `tailscale` en lugar de la IP. Detalle en
[docs/SETUP_LAN.md](docs/SETUP_LAN.md#enlace-por-tailscale). Linux tiene la app completa
(`.deb` para Debian/Ubuntu): captura el audio del sistema por PulseAudio/PipeWire, transcribe,
traduce y puede ser anfitrión o visor. En Debian/Ubuntu se instala con
`curl -fsSL https://raw.githubusercontent.com/NubaraApp/nubara-talk/main/scripts/install-linux.sh | bash`.
Ver [docs/LINUX.md](docs/LINUX.md).

1. Conecta ambos equipos a la misma red privada (o a la misma tailnet) y averigua la IPv4 del anfitrión.
2. En el anfitrión, desde el proyecto, ejecuta el siguiente comando con su IPv4.
   Para alojar la conexión en Windows, instala OpenSSL y agrégalo a PATH. Sustituye `./.venv/bin/python` por `.\.venv\Scripts\python.exe`.

   ```bash
   ./.venv/bin/python -m src.ui.lan 192.168.1.20
   ```

3. Copia **solo** `data/lan/pair.json` del anfitrión a `data/lan/viewer.json` en el
   proyecto del segundo equipo. Si el visor usa el instalador de Windows, colócalo
   en `%LOCALAPPDATA%\com.nubara-talk.app\data\lan\viewer.json`. El archivo concede acceso a las reuniones, así que
   compártelo únicamente con el equipo que usarás como visor.
4. Si el firewall lo solicita, permite el TCP **8776** en la red privada del
   anfitrión. Sal de ambas apps desde la bandeja, vuelve a abrirlas e inicia la
   captura en el anfitrión. Si capturas desde la instalación de Windows, mueve
   la carpeta `data/lan` generada por el comando al directorio de datos de la app.

Si cambia la IP, vuelve a generar el archivo y cópialo de nuevo al visor. Generar el
archivo también renueva su credencial. Para volver al modo independiente, quita
`data/lan/pair.json` del anfitrión o `data/lan/viewer.json` del visor y reinicia la
app correspondiente.

## Tests

```bash
./.venv/bin/python -m pip install -r requirements-dev.txt
./.venv/bin/python -m pytest
```

Los de integración (`-m integration`) levantan sockets en `127.0.0.1` y necesitan
`openssl` en `PATH`. Detalle de qué cubren en [docs/SETUP_LAN.md](docs/SETUP_LAN.md#11-tests).

En Windows, paso a paso —requisitos, tests, GitHub Actions y la prueba manual Mac ↔
Windows con su lista de comprobación— en [docs/TESTING_WINDOWS.md](docs/TESTING_WINDOWS.md).

## Licencia

MIT
