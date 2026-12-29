# Decisiones de arquitectura

ADRs cortos. Cada uno registra qué se decidió y qué se descartó, para no reabrir la
discusión en tres meses.

---

## ADR-001 — Sin diarización de hablantes

**Decisión:** no se identifican hablantes por voz.

**Motivo:** dos pistas independientes ya responden quién habla. `mic` es el usuario,
`sys` son los demás. pyannote es pesado, frágil y agrega latencia para resolver un
problema que la topología de captura ya resolvió gratis.

**Costo aceptado:** si hay dos personas físicamente en la misma sala compartiendo el
micrófono, se mezclan en la pista `mic`. Es un caso que no nos interesa: el uso real es
videollamada.

---

## ADR-002 — Captura del sistema vía BlackHole, no ScreenCaptureKit

**Decisión:** F0 usa BlackHole 2ch + Multi-Output Device.

**Motivo:** funciona hoy, sin escribir Swift ni empaquetar un helper firmado. Permite
llegar a un spike verificable en horas, no en días.

**Descartado por ahora:** ScreenCaptureKit y Core Audio Process Taps (macOS 14.4+).
Son mejores —sin driver de terceros, sin que el usuario rompa el ruteo— pero requieren
un binario Swift y entitlements. Van en F4, detrás de la interfaz `AudioSource`.

**Costo aceptado:** el usuario tiene que instalar un driver y mantener activo el
Multi-Output. Es frágil: conectar auriculares lo desactiva. Por eso el spike lo detecta
y advierte.

---

## ADR-003 — Dos InputStream independientes, no un Aggregate Device

**Decisión:** un `sounddevice.InputStream` por pista, cada uno en su propio hilo.

**Motivo:** un Aggregate Device fuerza a los dos dispositivos a un reloj común y
introduce un punto de fallo compartido: si BlackHole se cae, se cae también el mic.
Con streams separados, cada pista falla sola.

**Sobre la deriva de reloj:** no importa. Las pistas nunca se mezclan muestra a muestra.
Cada una se transcribe por separado y los segmentos resultantes se alinean en la línea
de tiempo por `time.monotonic()`, que es el mismo reloj para ambas. Un desfase de
milisegundos entre relojes de hardware es irrelevante frente a turnos de habla de
segundos.

---

## ADR-004 — mlx-whisper en Apple Silicon

**Decisión:** `mlx-whisper` como motor de STT primario. `faster-whisper` int8 como
fallback en Intel.

**Motivo:** `mlx-whisper` usa la GPU por Metal. `faster-whisper` en Mac corre en CPU
—no hay CUDA— y rinde peor.

**Decisión asociada:** **una sola instancia del modelo**, compartida por las dos pistas,
con un lock y una cola de trabajos. Cargar dos instancias duplica la memoria y hace
competir a las dos pistas por la misma GPU, empeorando la latencia de ambas.

---

## ADR-005 — VAD con Silero, cortando por turnos

**Decisión:** Silero VAD. Los cortes se hacen en los límites de los turnos de habla,
nunca por ventana de tiempo fija.

**Motivo:** cortar cada N segundos parte palabras y frases al medio. Whisper depende del
contexto de la frase completa; un corte en mitad de una palabra degrada la transcripción
de los dos fragmentos resultantes.

---

## ADR-006 — Traducción con NLLB-200 en CTranslate2, no por CLI

**Decisión:** NLLB-200 distilled 600M sobre CTranslate2, local, para el subtitulado en vivo.

**Motivo:** el subtitulado en vivo necesita latencia de decenas de milisegundos y corre
sobre cada segmento. Un `subprocess` a la CLI de un LLM cuesta cientos de milisegundos
solo de arranque de proceso.

**La CLI se reserva** para traducción bajo demanda —"traducí esto bien"— donde la calidad
importa más que la latencia y el usuario está esperando de todos modos.

---

## ADR-007 — SQLite con FTS5

**Decisión:** SQLite, tabla `segments` + tabla virtual FTS5 sincronizada por triggers.

**Motivo:** un archivo, cero servidor, búsqueda de texto completo incluida. Las sesiones
son de miles de segmentos, no de millones: no hace falta nada más grande.

---

## ADR-008 — El LLM se invoca por CLI, no por API HTTP

**Decisión:** `subprocess` contra la CLI ya autenticada del usuario.

**Motivo:** no consume créditos de API y no requiere que el repo maneje ninguna clave.
**Nunca se escriben claves ni tokens en el repo, ni siquiera de ejemplo.**

---

## ADR-009 — UI en Tauri con sidecar Python

**Decisión:** Tauri para la UI, el proceso Python como sidecar, comunicados por
WebSocket local.

**Motivo:** el núcleo de audio y ML es Python y no se va a reescribir. Tauri da una app
nativa liviana sin empaquetar Chromium. El WebSocket local es la frontera más simple
entre los dos procesos.

---

## ADR-010 — Una instancia de Silero VAD por pista

**Decisión:** cada `TurnDetector` carga su propio modelo de VAD. `TurnDetector` lo carga
solo si no se lo pasan, para que compartirlo requiera hacerlo a propósito.

**Motivo:** el modelo es un LSTM con estado. Compartirlo entre las dos pistas mezcla el
contexto de una con el de la otra, y las decisiones de habla/silencio salen mal. Peor:
usarlo desde dos hilos a la vez corrompe el heap de torch. El proceso muere con SIGTRAP y
`BUG IN CLIENT OF LIBMALLOC: memory corruption of free block` dentro de
`slow_conv2d_forward_cpu`. Un test aislado de 600 iteraciones concurrentes no lo disparó;
la captura real sí, en menos de diez segundos.

**Costo aceptado:** ninguno medible. El modelo pesa ~2 MB y su costo por frame es de
0.069 ms.

**No confundir con ADR-004:** el modelo de STT sí es uno solo compartido. Ahí la
compartición es deliberada y está protegida por un lock y una cola, porque el modelo pesa
gigabytes y compite por la GPU. El VAD es lo contrario: barato y con estado por pista.

---

## ADR-011 — Turnos con corte por duración máxima y parciales

**Decisión:** el detector cierra un turno por silencio, pero también a los 15 s aunque el
habla siga. Mientras el turno está abierto emite parciales cada 2.5 s, que se guardan como
`provisional` y se pisan cuando el turno cierra como `confirmed`.

**Motivo:** `VADIterator`, el helper que trae silero-vad, solo cierra por silencio. Con
habla continua nunca emite el fin del turno: alguien que habla dos minutos seguidos no
produciría ni una línea hasta callarse. El corte por duración garantiza un piso de
frecuencia de actualización, y los parciales hacen que el texto aparezca mientras la
persona todavía está hablando.

**Costo aceptado:** un corte forzado puede caer en mitad de una palabra. Es el mismo
problema que ADR-005 quería evitar, pero acotado: pasa una vez cada 15 s de habla continua
en lugar de en cada ventana.

---

## ADR-012 — La CLI local va primero en la lista de candidatos

**Decisión:** `config/prompts.yaml` lista varias CLI y se usa la primera instalada. El
orden por defecto pone `ollama` antes que `claude`.

**Motivo:** el prompt lleva un fragmento literal de la reunión. Con una CLI local el texto
no sale de la máquina; con una remota viaja al proveedor. Para transcripciones de
reuniones eso es una diferencia real, y el default tiene que ser el conservador.

**Costo aceptado:** un modelo local da respuestas peores que uno grande. Se cambia con
`--cli claude`, que es una decisión consciente por invocación, no un default silencioso.
El spike imprime siempre si la CLI elegida es local o remota antes de mandar nada.

---

## ADR-013 — El prompt va por stdin, nunca por argv

**Decisión:** `subprocess.run(comando, input=prompt)`, sin `shell=True`.

**Motivo:** un tramo de reunión largo excede el límite de tamaño de los argumentos del
sistema. Y pasarlo por argv obliga a preocuparse por el quoting de un texto que viene de
una transcripción automática, que puede contener cualquier cosa. Por stdin no hay nada
que escapar.

---

## ADR-014 — NLLB-200 distilled 600M en CTranslate2, no la CLI del LLM

**Decisión:** el subtitulado en vivo lo hace NLLB-200 distilled 600M cuantizado a int8
sobre CTranslate2, en CPU. La CLI de F2 queda para "traducí esto bien" bajo demanda.

**Motivo:** presupuesto de latencia. Medido en este equipo, NLLB traduce un segmento de
reunión en 199 ms de mediana; el mismo texto por `ollama run gemma4` tarda del orden de
segundos y hay que pagarlo en cada turno de las dos pistas. Además NLLB es un modelo de
traducción: no reformula ni comenta, que es exactamente lo que se quiere en un subtítulo.

**Costo aceptado:** 621 MB de modelo en disco y un dependencia más (`transformers`, sólo
por el tokenizer). NLLB traduce peor los nombres propios y las frases a medias que salen
de un parcial de STT.

---

## ADR-015 — La traducción vive en su propio hilo, con descarte de parciales

**Decisión:** `TranslationWorker` tiene cola e hilo propios. El motor de STT le entrega
resultados y sigue. Los finales tienen prioridad y un parcial se descarta si ya entró uno
más nuevo de la misma pista.

**Motivo:** el motor de STT llama a sus callbacks desde el hilo de inferencia. Traducir
ahí sumaría 200 ms al turno siguiente de las dos pistas. El descarte es el mismo criterio
de ADR-009: el texto de un parcial viejo ya está obsoleto antes de salir de la cola.

**Costo aceptado:** un segundo hilo compitiendo por CPU con Whisper. En Apple Silicon
Whisper corre en la GPU vía MLX, así que la pelea es menor de lo que parece.

---

## ADR-016 — El process tap va en un helper de Swift, no en Python

**Decisión:** `SwiftTapSource` lanza un binario de Swift que crea el Core Audio Process
Tap y escribe float32 mono por stdout. Python lee el pipe, remuestrea y entrega
`AudioChunk`, igual que `BlackHoleSource`.

**Motivo:** `AudioHardwareCreateProcessTap`, `CATapDescription` y el IOProc son API de
Objective-C y bloques de tiempo real. Manejar eso desde Python con ctypes es posible y es
una mala idea: el IOProc corre en un hilo de tiempo real y el GIL no tiene lugar ahí.
Además el tap necesita identidad de bundle firmada para que el sistema le pueda dar
permiso, y un intérprete de Python no la tiene.

**Costo aceptado:** hay que compilar en la primera corrida (`swiftc`, unos segundos) y
un proceso más vivo durante la captura. El helper se recompila solo si el `.swift` es más
nuevo que el binario.

---

## ADR-017 — `read()` no puede terminar antes de que la captura arranque

**Decisión:** las fuentes llevan `_ever_started`. El iterador de `read()` sólo termina si
la captura llegó a correr y ya paró.

**Motivo:** el consumidor arranca su hilo antes que la fuente. Antes, si `start()` se
demoraba más que el timeout de la cola, `read()` veía la cola vacía y `_running` en False
y terminaba sin haber leído nada. No era teórico: compilar el helper de F4 dejó la
máquina lo bastante ocupada como para que las dos pistas devolvieran cero muestras.

---

## ADR-018 — La UI es una ventana tonta y un sidecar de Python

**Decisión:** Tauri muestra `src/ui/web` y lanza `python -m src.ui.server`. Se hablan por
un WebSocket en 127.0.0.1. En Rust no hay nada de lógica: sólo abrir la ventana, arrancar
el sidecar y matarlo al cerrar.

**Motivo:** todo lo que hace la app ya está en Python — captura, VAD, Whisper, NLLB,
SQLite, el puente al LLM. Reescribir cualquier parte en Rust sería duplicarla. Y el modelo
de STT tarda segundos en cargar: si viviera en el proceso de la ventana, cada arranque de
la UI lo pagaría de nuevo.

**Costo aceptado:** hay dos procesos que pueden desincronizarse, y el sidecar hay que
matarlo explícitamente al cerrar la ventana o queda un Python huérfano capturando audio.
El cierre normal lo resuelve el manejador de `RunEvent::Exit`. Ese manejador **no** corre
si la app se cae o la matan con una señal, así que el sidecar además vigila a su padre y
se apaga solo cuando `getppid()` cambia. Verificado matando la app con `pkill`.

---

## ADR-019 — El frontend es HTML plano, sin bundler ni framework

**Decisión:** módulos ES servidos tal cual, sin npm en el frontend y sin build. El
armazón es `index.html`; lo que pinta algo vive en `components/`, las utilidades en
`lib/` y el aspecto en `styles/`.

**Motivo:** la UI son tres cosas: una lista que crece, una selección y un par de
formularios. Un framework agregaría un paso de build, un `node_modules` y una cadena de
dependencias más larga que todo el resto del proyecto junto. `npm` aparece una sola vez,
para bajar el binario del CLI de Tauri. Los módulos ES dan la separación en archivos sin
pedir nada de eso a cambio.

**Costo aceptado:** el estado se maneja a mano y cada componente recibe sus nodos del
armazón. Servir por `file://` deja de funcionar: los módulos ES piden HTTP, que es lo que
hacen Tauri y el comando del README.

---

## ADR-020 — El WebSocket escucha sólo en 127.0.0.1

**Decisión:** `HOST = "127.0.0.1"`, nunca `0.0.0.0`.

**Motivo:** por ese socket pasa la transcripción completa de la reunión. En `0.0.0.0`
cualquiera en la misma red WiFi podría leerla. No hay autenticación porque no hace falta:
el socket no es alcanzable desde afuera de la máquina.

**Costo aceptado:** no se puede abrir la UI desde otro dispositivo. Es intencional.

**Corrección posterior.** El socket de la ventana sigue sólo en `127.0.0.1`. Para ver
una reunión desde otro equipo hay un segundo socket, opcional, cifrado y autenticado, que
no expone la UI ni los controles. Ver ADR-049.

---

## ADR-021 — La captura nativa sólo funciona lanzada desde la app

**Decisión:** el process tap de F4 se usa desde `Nubara Talk.app` instalada en
`/Applications`. Desde una terminal no se usa: se deja `BlackHoleSource`.

**Motivo:** no es una preferencia, es cómo funciona el permiso. El mismo binario del
helper, con el mismo código, devuelve silencio absoluto lanzado desde la terminal y audio
real lanzado por la app. Lo que cambia es a quién le atribuye el sistema la captura: el
`.app` firmado tiene identidad y permiso; un binario suelto en `build/` no.

**Costo aceptado:** los spikes de línea de comandos no pueden probar el tap. Para eso está
la casilla *captura nativa* en la ventana. Y la app queda firmada ad-hoc, así que el
permiso se pierde si se recompila y cambia el hash.

---

## ADR-022 — La respuesta va en el idioma del fragmento, no en el mío

**Decisión:** `answer_language()` mira el campo `lang` de los segmentos elegidos y le pide
al LLM que conteste en ese idioma. La UI puede forzarlo, pero el default es automático.

**Motivo:** la respuesta es para leérsela a quien preguntó. Si en la reunión te preguntan
en inglés, una respuesta en español no sirve para nada: habría que traducirla en la
cabeza, en voz alta y con la reunión esperando. El caso de uso del proyecto es
justamente ese — reuniones en inglés.

**Corrección posterior.** La primera versión aplicaba esta regla a todas las plantillas
y rompía la de traducir: pedía traducir un texto en inglés *al inglés*, y devolvía el
original sin tocar. El idioma depende de la acción, no sólo del fragmento. Ahora cada
plantilla lo declara en `config/prompts.yaml`:

- `idioma: fragmento` — contestar en el idioma en que hablaron. Es el de `responder`.
- `idioma: propio` — en el idioma en que yo leo. Es el de traducir, explicar y resumir.

El valor se valida al cargar el archivo: un `idioma` desconocido falla ahí y no en medio
de una reunión.

**Costo aceptado:** si Whisper se equivoca de idioma, la respuesta sale en el idioma
equivocado. Por eso el selector de la UI tiene español e inglés fijos además de
automático.

---

## ADR-023 — Las acciones viven encima de cada frase, no en un panel

**Decisión:** al pasar el mouse por una frase aparece una barra flotante con las
plantillas de `config/prompts.yaml`. Actúa sobre esa frase sola, o sobre toda la
selección si la frase ya estaba elegida.

**Motivo:** en una reunión, cada segundo que el usuario pasa buscando un botón es un
segundo que dejó de escuchar. Las acciones tienen que estar donde ya está mirando, que es
el texto. El panel lateral sigue existiendo para trabajar sobre varias frases juntas.

**Costo aceptado:** la barra tapa un poco de la burbuja de arriba. Se posiciona con
`bottom: 100%` para no cubrir la etiqueta de quién habló, que es lo que se lee primero.

---

## ADR-024 — Las sesiones se guardan con reloj de pared

**Decisión:** `sessions.started_at` y `ended_at` usan `time.time()`, no
`time.monotonic()`. Los tiempos de cada segmento siguen siendo relativos al arranque
de la sesión, medidos con `monotonic`.

**Motivo:** `monotonic` cuenta desde que arrancó la máquina. Ordena bien, pero no se
puede mostrar como fecha, y la lista de sesiones quedaba con identificadores hexadecimales
en vez de "Hoy 15:42".

**Costo aceptado:** las sesiones viejas quedaron con valores monotónicos. La UI las
reconoce porque son números chicos y les muestra el id, como antes.

---

## ADR-025 — La barra flotante necesita un puente invisible

**Decisión:** cada burbuja tiene un `::before` transparente de 14 px que ocupa el hueco
de arriba, entre ella y la burbuja anterior.

**Motivo:** sin eso, al mover el mouse hacia la barra de acciones se salía de la caja de
la burbuja por ese hueco, `:hover` se apagaba y la barra desaparecía antes de que se
pudiera hacer clic. Es el clásico problema de los menús que se abren hacia arriba. El
puente es hijo de la burbuja, así que estando encima de él la burbuja sigue en `:hover`.

**Costo aceptado:** esa franja de 14 px pertenece a la burbuja de abajo, así que la de
arriba pierde el `:hover` un poco antes de lo que el ojo espera. Es el hueco entre las
dos, donde no hay nada que tocar.

---

## ADR-026 — El modelo contesta sin razonar, salvo que se le pida

**Decisión:** el candidato `ollama` por defecto lleva `--think=false`. Queda un segundo
candidato, `ollama-razonando`, con el razonamiento prendido, elegible desde la ventana.

**Motivo:** medido con la misma pregunta y el modelo ya cargado, **4.10 s razonando
contra 0.46 s sin razonar**. Casi todo el tiempo de espera era razonamiento que
`--hidethinking` escondía: se generaba igual, y había que esperarlo igual. En una reunión,
cuatro segundos con la ventana diciendo "pensando…" es una eternidad.

Ojo con la forma del flag: `--think false` **no** lo apaga — ollama lo interpreta como
otra cosa y termina imprimiendo el razonamiento dentro de la respuesta. Hay que escribirlo
`--think=false`.

**Costo aceptado:** sin razonar las respuestas son más cortas y más planas. Para
`responder` en medio de una reunión es lo que se quiere; para resumir un tramo largo,
puede no serlo. Por eso el otro candidato sigue ahí, a un clic.

---

## ADR-027 — La respuesta se escribe a medida que sale

**Decisión:** `LlmCli.run()` acepta un `on_chunk` y el sidecar reenvía cada trozo por el
WebSocket. La ventana pinta el texto mientras el modelo escribe.

**Motivo:** con respuestas largas o con una CLI remota, esperar en silencio a que termine
se siente roto. Ver aparecer las primeras palabras dice que algo está pasando.

**Costo aceptado:** poco, pero conviene ser honesto con cuánto sirve. Con
`--hidethinking`, ollama no suelta una sola letra hasta terminar de razonar: medido, el
primer texto llegaba a los 5.4 s de una respuesta de 5.5 s. El streaming no arregla eso
— lo arregla ADR-026. Donde sí se nota es en respuestas largas y en `claude`.

**Detalle de implementación:** la limpieza de ANSI se hace sobre el texto acumulado y se
manda el delta, no trozo por trozo. Una secuencia de escape puede quedar partida entre
dos lecturas del pipe, y limpiando cada trozo por separado quedaría media secuencia
metida en la respuesta.

---

## ADR-028 — Las respuestas se guardan en la base, no en la pantalla

**Decisión:** tabla `answers` con la respuesta, la CLI que la dio, el idioma, el
fragmento al que contesta, los turnos elegidos y, si es una ampliación, a qué respuesta
amplía. La ventana las apila, la más nueva arriba, y al abrir una sesión vieja vienen con
la transcripción.

**Motivo:** en una reunión uno pide varias seguidas. Que pedir la siguiente borrara la
anterior hacía perder el hilo justo cuando más se necesita compararlas. Y guardarlas sólo
en memoria de la ventana significaba perderlas al cerrarla.

**Costo aceptado:** una tabla más y una decisión de retención que todavía no está tomada
— hoy no se borra nada. Cuando el archivo pese, habrá que decidir.

---

## ADR-029 — Respuesta corta primero, ampliación a pedido

**Decisión:** dos plantillas. `responder` contesta en menos de un segundo con la CLI
rápida. `ampliar` toma esa respuesta y la desarrolla — versión completa, dos alternativas
de tono y qué tener en cuenta — usando la CLI que razona.

**Motivo:** son dos necesidades distintas en momentos distintos. Mientras el otro habla
hace falta algo en pantalla ya, aunque sea corto, para ir pensando. Cuando hay un hueco,
conviene algo más trabajado. Medido: 0.73 s la corta, 14.83 s la ampliada.

**Implementación:** la plantilla declara `cli: ollama-razonando` y el servidor la usa si
está instalada; si no, cae a la de siempre en vez de fallar. Y como usa `{respuesta}`,
la ventana sabe que no puede ofrecerla suelta: aparece como botón sobre cada respuesta
ya escrita, no en la barra de la frase.

**La ampliación se pide sola.** `responder` declara `ampliar_con: ampliar` y la ventana
la dispara apenas llega la respuesta corta. No se lanzan las dos a la vez, aunque
"al mismo tiempo" sea lo que uno querría: ollama atiende una generación por vez, así que
pedir la larga en paralelo retrasaría justo la que se quiere leer ya — y además la larga
necesita la corta como entrada. Encadenadas, la corta está en pantalla a los 0.7 s y la
larga se escribe debajo mientras se lee. Se apaga desde Ajustes.

---

## ADR-030 — La ventana pinta el poco markdown que los modelos usan

**Decisión:** negrita, código y viñetas. Nada más.

**Motivo:** la respuesta ampliada viene con `**Full Version**` y listas, y en texto plano
se lee como ruido. Un renderizador de markdown completo sería una dependencia grande para
tres marcas.

**Seguridad:** el texto pasa por `escapeHtml` antes de cualquier reemplazo. Lo que
devuelve el modelo nunca llega al DOM como etiquetas — y ese texto viene de una
transcripción automática de lo que se dijo en una reunión, que no es una fuente confiable.

---

## ADR-031 — Las respuestas se agrupan: lo nuevo arriba, la ampliación pegada abajo

**Decisión:** cada pregunta forma un grupo. Los grupos se ordenan del más nuevo al más
viejo, arriba del todo el último. Dentro de un grupo, la respuesta corta va primero y su
ampliación pegada debajo.

**Motivo:** son dos necesidades que parecen contradecirse y no lo son. Lo último que
pediste tiene que estar arriba, porque en una reunión no hay tiempo de buscarlo. Pero la
ampliación no puede aparecer *encima* de la respuesta que amplía: mientras la larga se
escribe, empujaría hacia abajo justo el texto que se está leyendo.

Las dos primeras versiones eligieron una de las dos y perdieron la otra. Agrupar las
respeta a las dos.

El grupo es un `<details>` con un encabezado de un renglón: número, la frase que se
preguntó y la hora. Sólo queda abierto el de arriba. Con todos abiertos el panel volvía a
ser un muro de texto donde no se veía dónde terminaba una respuesta y empezaba la otra,
que es exactamente lo que el agrupado venía a resolver.

**Costo aceptado:** para leer una respuesta vieja hay que abrir su grupo. Es un clic, y
sólo pasa con las que ya se leyeron.

---

## ADR-032 — Un cuadro de instrucciones que viaja en cada prompt

**Decisión:** un `textarea` en la ventana con quién es el usuario, en qué situación está y
cómo quiere que le contesten. Va como `{instrucciones}` en `responder`, `ampliar`,
`aclarar` y `resumir`. Se guarda en la máquina, no en la base.

**Motivo:** el modelo sabe qué se dijo, pero no quién sos ni qué te estás jugando. La
misma frase pide respuestas muy distintas según si el que pregunta es un cliente enojado
o un compañero de equipo. Medido con `We should also discuss the migration timeline`:

- sin instrucciones: *"We don't have any immediate concerns regarding the migration timeline."*
- con "cliente que ya se quejó dos veces, no prometas fechas, tono firme pero
  conciliador": *"We understand your concern... We are actively managing this process with
  a focus on stability and thorough testing."*

**Decisiones de detalle.** El bloque se arma en el servidor, no en la plantilla: sin
instrucciones, la plantilla dejaría un encabezado colgando de una sección vacía. Se
recorta a 2000 caracteres, porque un prompt gigante hace más lento al modelo sin mejorar
la respuesta. Y no va en `traducir_bien`: una traducción no debería cambiar según quién
la pide.

**Costo aceptado:** se guarda en `localStorage`, así que es una sola instrucción para
todo, no una por reunión. Si en algún momento hace falta por sesión, va a la base.

---

## ADR-033 — Responder al último mira la hora, no la pista

**Decisión:** el botón *Responder al último* elige el turno con el `t_start` más alto de
toda la transcripción, sin filtrar por pista.

**Motivo:** filtraba por la pista `sys` ("ellos"), que suena correcto y falla en la
práctica. El micrófono levanta también la voz de la sala, así que lo que dijo el otro
suele quedar en `mic`; y si el process tap no tiene permiso, `sys` queda muda del todo.
Medido en la sesión `0d951432e321`, de 18 turnos con sólo 2 en `sys`: el botón elegía
`sys-1` en el segundo 59,8 —una frase de un minuto antes— en vez del último turno real.

Tampoco alcanza con tomar la última burbuja del DOM: las burbujas se crean cuando llega
su primer parcial, y las dos pistas no siempre transcriben en el mismo orden. Por eso se
compara `t_start`.

**Costo aceptado:** si el último que habló fui yo, el botón contesta a mi propia frase.
Es visible al instante —la selección queda marcada antes de pedir nada— y se corrige con
un clic en la frase que sí interesa.

---

## ADR-034 — El resumen de la reunión es una respuesta más

**Decisión:** el botón *Resumen* manda la conversación entera al LLM y guarda lo que
vuelve en la tabla `answers`, con la plantilla `resumen_reunion`. No hay tabla, panel ni
protocolo aparte.

**Motivo:** un resumen es exactamente lo que ya hace el resto de la app —un prompt, una
CLI, un texto que vuelve— sólo que el fragmento es la reunión completa. Reusar `answers`
trae gratis el guardado, el historial al reabrir la sesión, el agrupado del panel y el
streaming mientras se escribe.

**Decisiones de detalle.**

*El eco entre pistas se saca antes de mandar.* El micrófono capta lo que suena por los
parlantes, así que la misma frase aparece en `mic` y en `sys` con menos de un segundo de
diferencia. Mandar las dos no sólo gasta contexto: el modelo lee la reunión como si cada
cosa se hubiera dicho dos veces. Se descarta un turno si otro de menos de 2,5 s antes
dice lo mismo ya normalizado, o lo contiene; ante el empate gana `sys`, que no tiene
ruido de sala. Medido en `4031177656b3`: 6 turnos confirmados, 3 después del filtro.

*Si no entra, se resume por tramos.* Por encima de 6000 caracteres se corta en tramos sin
partir renglones, se resume cada uno con `resumen_parte` y después se resume el conjunto.
Es más lento y pierde algún detalle, pero es preferible a mandar un prompt que el modelo
va a truncar por el medio sin avisar. Medido en `ee0f5ea16438`, 160 turnos y 7745
caracteres: 2 tramos, 31 a 41 s de punta a punta con `ollama-razonando`.

*En `answers.fragmento` va una etiqueta, no la transcripción.* `"Reunión entera · 160
turnos · 2 tramos"`. El texto completo ya está en `segments` y guardarlo de nuevo
duplicaría la base; los turnos exactos quedan en `answers.turnos`.

*El timeout sube a 300 s para esta plantilla.* Los 120 s de siempre alcanzan para una
respuesta de dos frases, no para un resumen razonado de una reunión larga.

**Costo aceptado:** la calidad del resumen no puede superar a la de la transcripción. En
las pruebas el modelo repitió como datos de la reunión siglas que el reconocimiento de
voz había inventado. La plantilla le avisa que el texto viene de un ASR y que no cite al
pie de la letra lo que salió mal, pero no lo arregla: eso se arregla transcribiendo
mejor.

---

## ADR-035 — La sesión se llama como el resumen dice que se llama

**Decisión:** al terminar el resumen se hace una segunda llamada corta, con la plantilla
`titulo_reunion`, que devuelve un título de tres a ocho palabras. Se guarda en
`sessions.title` y pasa a ser el renglón de arriba de cada sesión en el panel; la fecha
y la cantidad de segmentos bajan al renglón chico.

**Motivo:** la lista decía `Hoy 17:12`, `Hoy 17:03`, `Hoy 16:59`. Cinco reuniones del
mismo día son cinco horas distintas y ninguna pista de cuál es cuál. El resumen ya sabe
de qué se trató; sólo faltaba escribirlo donde se busca.

**Decisiones de detalle.**

*El título sale del resumen, no de la transcripción.* El resumen ya decantó de qué se
trató, así que alcanza con un prompt corto sobre 3000 caracteres en vez de otra pasada
sobre la reunión entera. Medido: 0,46 s con `ollama` y `--think=false`.

*Se limpia lo que vuelve.* Se le pide un título solo, en un renglón y sin comillas, y
vuelve igual con `**Título:**` adelante, entre comillas o con un párrafo de yapa debajo.
`clean_title()` se queda con el primer renglón con texto, le saca el markdown, el
prefijo y las comillas, y lo corta a 80 caracteres.

*Si falla, no pasa nada.* El título se pide después de guardar el resumen y el error se
traga con un log. Quedarse sin nombre es molesto; perder el resumen porque no se pudo
nombrar sería absurdo.

**Costo aceptado:** una sesión que no se resumió no tiene título y sigue mostrando la
fecha. Es correcto: nadie escribió todavía de qué se trató. Y el título no se puede
editar a mano — si el modelo le erra, hay que volver a resumir.


## ADR-036 — La app abre en la lista de reuniones, no en una transcripción vacía

**Decisión:** hay dos pantallas y un solo encabezado. Al abrir, se ve `#home`: las
reuniones agrupadas por día (`Hoy`, `Ayer`, `jue 13 de ago`), con el título que puso el
resumen, la cantidad de segmentos y la hora. Un clic abre la reunión; `‹ Reuniones`
vuelve. La lista del panel derecho se fue: era la misma información en un lugar peor.

**Motivo:** la app abría en un lienzo vacío que decía "Nada todavía", y las reuniones
anteriores vivían apretadas en una lista de 260 px de alto al final del panel derecho,
debajo de las respuestas y del buscador. Pero abrir la app es, casi siempre, venir a
retomar algo que ya pasó. Lo que se busca tiene que ser lo que se ve.

**Decisiones de detalle.**

*Un solo encabezado para las dos vistas.* Los botones que no tienen sentido sin una
reunión adelante (`Responder al último`, `Resumen`, el título) llevan `.solo-reunion` y
se van con la vista. El botón grande cambia de texto según dónde se está: `Nueva
reunión` en el inicio, `Empezar`/`Parar` adentro. Dos encabezados en paralelo habrían
duplicado el estado de conexión, los ajustes y el punto de grabación.

*La hora no se dice dos veces.* Una reunión sin resumir no tiene título, así que el
nombre que le queda es la fecha: en esas filas la columna derecha se deja vacía en vez
de repetir la misma hora a 60 px de distancia.

*El aviso de que algo está grabando vive en el inicio.* Con dos pantallas se puede
volver a la lista con el micrófono abierto. La franja roja de arriba dice cuál es la
reunión viva y la devuelve de un clic — sin recargar la transcripción, que ya está en
pantalla y tiene los parciales que la base todavía no vio.

*Buscar en el inicio filtra local.* Son 50 sesiones como mucho: filtrar por título y
fecha en memoria da resultados mientras se escribe y no toca el sidecar. El buscador de
adentro sigue siendo el de FTS5, que es otra cosa — busca en lo que se dijo.

**Costo aceptado:** el listado corta en 50 sesiones, que es lo que devuelve el sidecar.
Con más reuniones que eso van a faltar las viejas y va a hacer falta paginar.

## ADR-037 — El proyecto se llama nubara-talk

**Decisión:** el proyecto pasa de `granola-local` a `nubara-talk`. Cambian con él el
identificador del bundle (`com.granola-local.app` → `com.nubara-talk.app`), el del helper
del tap (`com.nubara-talk.tap`), el UID del agregado de salida
(`com.nubara-talk.multioutput`), el nombre del helper (`nubara-tap`), las variables de
entorno (`NUBARA_ROOT`, `NUBARA_TAP_*`), el archivo de la base (`data/nubara.sqlite`) y el
directorio del repo.

**Motivo:** el nombre viejo describía de dónde salió la idea, no lo que la cosa es.

**Costo aceptado — hay que migrar a mano tres cosas.** Ninguna la puede hacer el código:

*El permiso de audio se pierde.* macOS le da el permiso a un identificador de bundle, no
a un nombre ni a una ruta. Con `com.nubara-talk.app` el sistema ve una app nueva y vuelve
a preguntar: hay que aceptar de nuevo el micrófono y la grabación de audio del sistema, y
conviene borrar las entradas viejas de `granola-local` en **Privacidad y seguridad**, que
quedan huérfanas.

*El agregado de salida se duplica.* `make_multioutput.swift` es idempotente contra su
propio UID; con el UID nuevo no reconoce al viejo y crea un segundo dispositivo. El
"granola-local Multi-Output" hay que borrarlo desde Configuración de Audio MIDI y elegir
el nuevo como salida.

*La base no se mueve sola.* `DEFAULT_DB_PATH` apunta a `data/nubara.sqlite`; con la app
cerrada hay que renombrar `data/granola.sqlite` y sus archivos `-wal` y `-shm`. Sin eso
la app arranca contra una base vacía y las reuniones anteriores parecen desaparecidas,
aunque siguen en el disco.

---

## ADR-038 — Los componentes siguen la filosofía de shadcn/ui, sin la librería

**Decisión:** los tokens de diseño son variables CSS semánticas en `styles/tokens.css`;
cada primitiva es un archivo propio con su CSS al lado, y las variantes viajan en
atributos (`data-variant`, `data-size`) en vez de en clases sueltas. El código es del
proyecto: no hay dependencia que actualizar.

**Motivo:** es lo que hace shadcn/ui —copiar el componente al repo en vez de instalarlo—
y es lo único de esa filosofía que se puede sostener sin React ni Tailwind. Ningún
componente escribe un color literal, así que el tema oscuro es la lista de tokens otra
vez y nada más.

**Costo aceptado:** no se pueden pegar componentes de shadcn/ui tal cual; hay que
traducirlos a un nodo del DOM y una hoja de estilos. A cambio, agregar una variante es
una regla de CSS y no una cadena de clases repetida en cada uso.

---

## ADR-039 — Una barra por reunión: recetas de un clic y un campo para preguntar

**Decisión:** la reunión tiene al pie una sola barra con las recetas —las plantillas de
`config/prompts.yaml`— y un campo de texto libre. Las recetas corren sobre las frases
elegidas; lo escrito a mano va por la plantilla `pregunta_libre`, la única que recibe
`{pregunta}`. Sin frases elegidas, la pregunta va sobre la reunión: el sidecar arma el
fragmento con la transcripción y, si no entra en una pasada, manda el último tramo.

**Motivo:** antes sólo se podía pedir lo que tenía botón, y la barra aparecía recién al
elegir una frase. Toda pregunta que no fuera una de las cinco plantillas no tenía dónde
escribirse, y la ventana no mostraba nada que invitara a pedir algo hasta que uno
descubría que había que seleccionar primero. Con el campo siempre a la vista, la reunión
se usa como un chat sobre lo que se está diciendo, que es lo que uno hace con la
transcripción abierta al lado.

**Descartado:** un panel de chat aparte, con su propio historial. Habría duplicado el
panel de respuestas, que ya guarda cada pedido con su fragmento y su ampliación; una
pregunta escrita es una respuesta más y entra en la misma tabla, con la pregunta guardada
al lado para que el grupo se titule con ella al reabrir la reunión.

**Costo aceptado:** la barra ocupa lugar al pie aunque no se use, y una pregunta sin
selección sobre una reunión larga se contesta sobre el último tramo y no sobre el todo —
para eso está el resumen, que sí trabaja por tramos.

---

## ADR-040 — Cada respuesta lleva la etiqueta de su plantilla

**Decisión:** cada plantilla declara `etiqueta:` en `config/prompts.yaml` —respuesta,
ampliación, traducción, explicación, resumen, pregunta o título— y la ventana la pinta
en cada tarjeta, con un color por familia. Con dos familias o más aparece una fila de
filtros arriba del panel.

**Motivo:** el panel guarda todo lo que se pidió en la reunión (ADR-028) y en una reunión
larga son diez o quince tarjetas del mismo tamaño y el mismo tono. Buscar la traducción
que se pidió hace veinte minutos obligaba a leerlas. La etiqueta la sabe la plantilla, no
la tarjeta: es el único lugar donde ya está escrito qué hace cada prompt.

**Descartado:** deducirla del nombre de la plantilla en el frontend. Habría atado la
ventana a los ids del YAML, y agregar un prompt nuevo la habría dejado sin etiqueta o con
una equivocada. El nombre visible de cada etiqueta sí vive en la ventana: es texto de la
interfaz, y el YAML sólo declara la familia.

**Costo aceptado:** la lista de etiquetas está en tres lados —el validador de
`prompts.py`, el nombre en `components/ui/tag.js` y el color en `tokens.css`—, así que
una familia nueva toca los tres. A cambio, ninguna es inventada en tiempo de ejecución:
una etiqueta mal escrita hace fallar la carga del YAML en vez de pintar un color de más.

---

## ADR-041 — Los idiomas se eligen de a pares, y detectar se fija a los dos turnos

**Decisión:** `Ajustes` tiene un solo control de idiomas con los pares de siempre
—detectar, `ellos inglés · vos español`, los dos en uno— y esconde los dos desplegables
por pista detrás de `elegir uno por uno…`. El valor de fábrica es detectar los dos. Con
una pista en detectar, el motor la deja a criterio de Whisper turno a turno hasta que dos
finales de más de 1,5 s coinciden; ahí fija ese idioma para el resto de la reunión y avisa
por el WebSocket (`language`).

**Motivo:** los dos desplegables por pista pedían dos decisiones para algo que en una
reunión se sabe de una —"esta es en inglés"—, y el valor de fábrica mentía: decía "yo
hablo español" en la máquina de cualquiera. Detectar sin fijar tampoco alcanzaba: Whisper
detecta sobre cada turno por separado, y sobre un "sí" o un "ajá" acierta poco, así que la
transcripción salía con frases sueltas en el idioma equivocado. Dos finales largos
seguidos que coinciden son evidencia suficiente, y de paso el modelo se ahorra el paso de
detección en todos los turnos que siguen.

**Descartado:** detectar una vez sobre el primer turno y listo. El primer turno de una
reunión suele ser "hola, ¿me escuchan?", y una sola muestra corta es justo la que peor
detecta. También se descartó re-detectar toda la reunión: una reunión que cambia de idioma
a la mitad existe, pero es rara, y a cambio de cubrirla se paga inestabilidad en todas las
demás.

**Costo aceptado:** una reunión que arranca en un idioma y sigue en otro queda fijada en
el primero; hay que elegir el par a mano. Y los dos primeros turnos de cada pista se
transcriben sin idioma fijo, así que pueden salir mal.

## ADR-042 — La app no crea dispositivos de audio: usa los que la Mac ya tiene

**Decisión:** la captura de la app es siempre el process tap nativo, colgado del
dispositivo de salida que el sistema ya tiene puesto, dentro de un agregado **privado**
que no aparece en Ajustes de Sonido ni en Audio MIDI Setup y que muere con el proceso. El
micrófono es la entrada por defecto del sistema; si esa entrada es un loopback o un
agregado (BlackHole, Loopback, un Multi-Output), se saltea y se usa el primer micrófono
real, avisando por qué. Si la salida por defecto cambia en medio de la reunión, el helper
rehace el agregado sobre la nueva. La app no crea, no borra y no cambia por defecto
ningún dispositivo de la máquina. Se fue la casilla `captura nativa`: ya no hay dos
caminos que elegir.

**Motivo:** el camino de BlackHole obligaba a instalar un driver, crear un Multi-Output
Device y **dejarlo como salida por defecto de la Mac**. Eso deja basura visible en los
ajustes del usuario, le rompe las teclas de volumen y se desarma solo cada vez que
enchufa auriculares. Peor: `scripts/make_multioutput.swift` cambiaba la salida por
defecto, y el instalador de BlackHole termina dejándolo como **entrada** por defecto, así
que la pista `mic` grababa el audio del sistema en vez del micrófono y todo salía
duplicado. Una app de reuniones no debe reconfigurar el audio de la máquina: detecta lo
que hay puesto y graba de ahí.

**Descartado:** dejar la casilla `captura nativa` con BlackHole como valor de fábrica. Un
camino que sólo funciona si el usuario mantiene a mano una configuración global frágil no
es un valor de fábrica, es una trampa. `BlackHoleSource` queda para los spikes de
terminal, que no tienen identidad de app y por eso no pueden usar el tap (ADR-021).

**Costo aceptado:** el process tap pide macOS 14.4+ y el permiso de grabación de audio
del sistema, y sólo anda lanzando la app desde `/Applications`. Y si la salida cambia a
un dispositivo con otra frecuencia de muestreo, el helper reajusta con interpolación
lineal en vez de rehacer la cabecera del protocolo: peor calidad en ese tramo, a cambio
de no cortar la sesión.

## ADR-043 — El sidecar se arregla el PATH al arrancar

**Decisión:** al iniciar, el sidecar completa su `PATH` con el del shell de login
(`$SHELL -lc 'printf %s "$PATH"'`) y con los lugares donde de hecho se instalan estas
herramientas: `/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin`, `~/.cargo/bin`.
Vive en `src/llm/paths.py` y se llama una sola vez, desde `Hub.__init__`.

**Motivo:** lanzada desde el Finder, la app no hereda el entorno del shell sino el de
launchd: `/usr/bin:/bin:/usr/sbin:/sbin` y nada más. `ollama` está en `/usr/local/bin` y
`claude` en `~/.local/bin`, así que `shutil.which` no encontraba ninguno de los dos y la
ventana decía *"Ninguna CLI de cli.candidatos está instalada. Probé: ollama (ollama),
ollama-razonando (ollama), claude (claude)"* con las dos instaladas y andando. Desde una
terminal funcionaba, empaquetada no: el peor tipo de bug, porque el mensaje acusaba a la
configuración y el problema era del entorno.

**Descartado:** poner rutas absolutas en el catálogo. Funciona en un equipo y se rompe en
el siguiente, y obliga al usuario a saber dónde quedó instalado cada binario. También se
descartó lanzar el sidecar desde un shell de login en `main.rs`: mete un proceso de más en
el medio y el `kill` al cerrar ya no llega al Python.

**Costo aceptado:** el arranque paga hasta cuatro segundos si el `.zshrc` del usuario es
lento, una sola vez y en el peor caso. Y un `PATH` armado a mano puede incluir un
directorio que el usuario había sacado a propósito.

## ADR-044 — Un modelo es un tipo, no solamente una CLI

**Decisión:** el catálogo de modelos deja de ser una lista de comandos y pasa a ser una
lista de modelos con `tipo`: `cli` (subprocess, como siempre), `ollama` (la API del
demonio), `openai` (cualquier servidor con esa API: LM Studio, llama.cpp, vLLM, OpenAI,
Groq, OpenRouter, DeepSeek…) y `anthropic`. Vive en `config/modelos.yaml`, que **escribe
la ventana** desde Ajustes ▸ Modelos: se ve el estado real de cada uno, se baja el que
falta, se precarga el que está frío y se agrega uno nuevo desde un preajuste. Lo que había
en `cli.candidatos` se migra solo la primera vez, y los `ollama run X` se convierten a
tipo `ollama`.

**Motivo:** ADR-008 eligió la CLI para no manejar claves ni gastar créditos, y sigue
siendo el camino por defecto —local primero, ADR-012—, pero no alcanzaba para dos cosas
que sí se piden. Una: hay modelos locales que no traen CLI, y por CLI la app no puede
saber si el modelo está bajado, bajarlo ni dejarlo caliente. Dos: sin poder conectar una
API, cambiar de modelo significaba editar YAML a mano y reiniciar. El error de "no hay
CLI" no ofrecía ninguna salida desde la ventana; ahora abre el panel donde se arregla.

Va en `config/modelos.yaml` y no en `config/prompts.yaml` porque ese archivo está lleno de
comentarios que explican por qué cada plantilla dice lo que dice, y reescribirlo desde la
ventana los borraría.

**Claves:** no van al repo. Viven en `~/.config/nubara-talk/claves.json` con permisos
0600, y si la variable de entorno correspondiente ya está exportada, esa gana. La ventana
nunca recibe el valor de una clave: sabe si está puesta y de dónde salió.

**Descartado:** una librería por proveedor. La llamada es un POST con streaming; `urllib`
alcanza y no suma dependencias. También se descartó que la ventana hable HTTP directo con
ollama: la CSP de Tauri sólo permite el WebSocket del sidecar, y así el catálogo y las
claves quedan de un solo lado.

**Costo aceptado:** con un modelo remoto el fragmento de la reunión sale de la máquina.
Por eso cada modelo dice `local` o `remoto` en el desplegable y en el panel, y la lista
sigue arrancando por uno local.

---

## ADR-045 — Arrancar la captura avisa en cada paso y no espera para siempre

**Decisión:** `start_capture` emite un `status` antes de cada paso (modelo, traductor,
abrir las pistas, arrancar la captura) y corre cada paso del audio con límite de tiempo.
Si un paso no vuelve, la reunión falla con un error que dice cuál fue y qué hacer, en vez
de quedarse callada. El intento siguiente falla al toque, porque el hilo trabado se quedó
con el lock y esperarlo sería colgarse otra vez, en silencio.

**Motivo:** CoreAudio se traba cada tanto adentro de `Pa_StartStream`, esperando un mutex
del HAL que no se suelta nunca —visto en un `sample` del sidecar, con el hilo parado en
`HALB_IOThread::StartAndWaitForState`—. Como `start_capture` corría entero en un hilo y
recién avisaba al final, la ventana quedaba en "arrancando…" sin error, sin estado y sin
forma de saber si la app seguía viva. El diagnóstico no estaba en el código: había que
samplear el proceso. Eso es un bug de la app, no del sistema operativo.

Por la misma razón `stop_capture` contesta siempre, incluso cuando no había nada
corriendo: una ventana con la vista vieja pidiendo parar se quedaba esperando un `state`
que nunca llegaba.

**Descartado:** matar el hilo trabado. En Python no se puede, y forzarlo desde CoreAudio
tampoco: el mutex que espera es del HAL. Se lo abandona como hilo demonio y se avisa que
hay que reiniciar. Tampoco se reintenta solo: si el HAL quedó trabado, reintentar traba
otro hilo más.

**Costo aceptado:** el límite es de 30 s porque lo único que legítimamente tarda ahí es
el permiso de micrófono, que lo contesta una persona. A los 6 s la ventana lo dice, para
que la espera no parezca un cuelgue.

---

## ADR-046 — El aire de la transcripción separa intervenciones, no frases

**Decisión:** el detector cierra un turno con 800 ms de silencio, no con 400, y la ventana
apila las frases seguidas de la misma pista como una sola intervención: una sola vez quién
habla y a qué hora, y 4 px entre frase y frase en lugar de 18. La tanda se corta cuando
habla la otra pista, cuando hay más de 20 s de silencio o cuando la tanda ya lleva 60 s
—para que la hora vuelva a estar a la vista en un monólogo largo—.

**Motivo:** medido sobre 408 pares de turnos consecutivos de la misma pista en reuniones
reales guardadas, el silencio entre dos tramos de la misma frase tiene mediana 0.88 s. Con
el corte en 400 ms, el 25 % de los turnos quedaba en tres palabras o menos: la
transcripción se leía como una lista de fragmentos sueltos —"en", "de los materiales de
allá"— y seguir a quien hablaba costaba. Los 800 ms fusionan el 46 % de esos cortes.

Lo visual es la otra mitad del problema y es la que se puede arreglar sin tocar nada del
audio: aunque el corte sea correcto, una tarjeta completa por frase —nombre, hora y aire—
convierte una intervención en ocho bloques.

**Descartado:** unir los turnos en la base o en el sidecar. Cada turno es la unidad que se
elige, que se le manda al LLM y que la traducción pisa por índice; fusionarlos obligaría a
rehacer las tres cosas para resolver algo que es de lectura. Agrupar en la ventana deja
cada frase seleccionable por separado.

**Costo aceptado:** el `final` de cada turno llega 400 ms más tarde. No se nota porque los
parciales siguen apareciendo cada 2.5 s (ADR-011). Y con turnos más largos, el corte
forzado a los 15 s cae más seguido; ese sí puede partir una palabra, pero queda dentro de
la tanda y se lee corrido.

---

## ADR-047 — La sesión abierta se vigila desde el sidecar, no desde la ventana

**Decisión:** mientras hay captura, un hilo por sesión mira cada 15 s cuánto hace que no
llega un resultado del motor. Cada 30 min recuerda que se sigue grabando (`escuchando`).
A mitad del plazo de inactividad avisa que nadie habla (`inactividad`, estado `aviso`), y
al cumplirse el plazo para la captura sola (estado `parando`). El plazo lo elige el
usuario en Ajustes ▸ "Parar si nadie habla" —20 min de fábrica, "nunca" desactiva sólo el
corte, no el aviso— y viaja en el mensaje de arranque.

**Motivo:** el micrófono abierto no se ve. La reunión termina, la ventana queda atrás de
otra cosa y la captura sigue grabando silencio durante horas: gasta batería y CPU, y deja
la transcripción llena de ruido de oficina que después el resumen tiene que atravesar.

**Descartado:** vigilar desde la ventana con un `setInterval`. La ventana puede estar
cerrada, minimizada o dormida —y ahí es justo cuando el olvido pasa—; el sidecar es el
que tiene el micrófono, y es el único que puede soltarlo. Tampoco se mide el silencio con
el nivel de audio: el motor ya decide qué es voz, y usar su último resultado no agrega
ningún camino nuevo que pueda equivocarse distinto.

**Costo aceptado:** el reloj del silencio arranca con el último resultado del motor, así
que una reunión de escucha —una charla donde uno no habla ni le llega audio del sistema—
se corta como si se hubiera olvidado. Por eso el aviso llega a mitad de camino y no
encima del corte: volver a hablar lo cancela, y "nunca" está a un clic.

---

## ADR-048 — Parar la reunión pide el resumen

**Decisión:** cuando la captura pasa de corriendo a parada, la ventana pide sola el
resumen de esa reunión. Vale igual si paró el botón o si paró el vigía por inactividad.
No se pide si la pantalla ya está mirando otra reunión, si hay un resumen escribiéndose o
si no se transcribió nada. Se apaga en Ajustes ▸ "Resumir al parar".

**Motivo:** parar es el final de la reunión, y después de parar el resumen se pide
siempre. Era un clic más en el único momento en que uno ya se está yendo: el resumen
tarda minutos y arrancaba tarde, cuando la ventana ya estaba cerrada.

**Descartado:** dispararlo desde `stop_capture`, del lado del sidecar. El resumen necesita
lo que sabe la ventana —el idioma de la respuesta, las instrucciones, qué CLI contesta—, y
el sidecar tendría que guardarse una copia de esos ajustes para poder pedirlo. Con el
`state` que ya vuelve al parar alcanza, y el camino del resumen sigue siendo uno solo.

**Costo aceptado:** parar gasta una llamada al LLM aunque uno no vaya a leer el resumen.
Es la casilla de Ajustes lo que lo evita. Y sobre una reunión sin nada transcrito no se
pide nada: ahí el sidecar sólo devolvería un error.

---

## ADR-049 — Enlace LAN: un visor de sólo lectura por WebSocket cifrado

**Decisión:** un equipo anfitrión puede compartir sus reuniones con un equipo visor de
la misma red. `python -m src.ui.lan <IPv4 privada>` genera en `data/lan/` un certificado
EC autofirmado y `pair.json` con la URL `wss://IP:puerto`, la huella SHA-256 del
certificado y un token aleatorio. Ese archivo se copia al visor como
`data/lan/viewer.json`. Con `pair.json` el anfitrión abre un segundo socket TLS en esa IP,
aparte del de `127.0.0.1`. Con `viewer.json` el sidecar del visor no carga motor ni base:
hace de puente entre su ventana local y el anfitrión (`mirror`).

**Seguridad:**
- El visor fija el certificado: compara la huella antes de mandar nada, así que el token
  nunca viaja a un servidor que no sea el anfitrión.
- El primer mensaje tiene que ser el token, en menos de 5 s, comparado en tiempo
  constante. Si no, se cierra con 1008.
- El visor sólo puede pedir `sessions`, `transcript`, `answers` y `search`. Cualquier
  otro tipo cierra la conexión. El puente ya lo filtra, y el anfitrión lo vuelve a
  comprobar porque es el único que puede hacer cumplir la regla.
- Al visor sólo llegan los eventos de `SHARED_EVENTS`: no ve catálogo de prompts,
  modelos, claves ni progreso de descargas.
- `data/lan/` y sus archivos quedan legibles sólo para el usuario: bits POSIX en macOS,
  ACL con `icacls` en Windows, donde `chmod` no alcanza.

**Fallos visibles:** un `viewer.json` roto o incompleto no tumba el sidecar; la ventana
entra en modo visor y dice por qué no conecta. Si el anfitrión no puede abrir el socket
LAN (típicamente porque la IP del archivo cambió por DHCP), lo anota en el log y se lo
avisa a cada ventana que se conecta.

**Descartado:** escuchar en `0.0.0.0` con el socket de siempre. Expone los controles
(arrancar, preguntar al LLM, bajar modelos) a toda la red, y obliga a meter
autenticación en el camino local, que hoy no la necesita.

**Costo aceptado:** el emparejamiento es a mano —copiar un archivo— y la IP queda fija
en él. Regenerar el enlace cambia el token e invalida al visor anterior. No hay
descubrimiento automático ni más de un anfitrión por visor.

---

## ADR-050 — El enlace LAN acepta IPs de Tailscale

**Contexto:** el enlace de ADR-049 sólo acepta IPv4 privadas, así que anfitrión y visor
tienen que estar en la misma red. Para conectarlos desde redes distintas se evaluó un
servidor puente en la nube (Railway).

**Decisión:** aceptar también el rango `100.64.0.0/10`, el que asigna Tailscale.
`python -m src.ui.lan tailscale` lee la IP con `tailscale ip -4`. Todo lo demás del enlace
queda igual: mismo certificado fijado, mismo token, mismo filtro de sólo lectura.

**Por qué no un puente en la nube:** las transcripciones pasarían por un tercero en una
app que existe para no hacer eso; el certificado fijado deja de proteger el tramo hasta el
anfitrión y habría que agregar cifrado de extremo a extremo; suma costo, un servicio que
operar y un punto de falla. Tailscale cifra con WireGuard de equipo a equipo y no hay
servidor nuestro en el medio.

**Riesgo aceptado:** `100.64.0.0/10` es espacio CGNAT. Algunos operadores lo usan para
direcciones de clientes, así que esa IP podría ser de la red del operador y no de una
tailnet. El riesgo es el mismo que con una IP privada en una red ajena: el token y el
certificado siguen siendo la barrera, no la IP.

**Linux:** sirve como visor. La captura del audio del sistema no existe todavía en Linux y
`make_source` lo dice con un error legible en vez de intentar cargar el tap de macOS. Los
tests corren en Linux, Windows y macOS en CI (`.github/workflows/tests.yml`).

---

## ADR-051 — Build de Linux sólo visor, con el Python del sistema

> **Reemplazado por ADR-053:** Linux ya tiene la app completa.

**Decisión:** Linux se distribuye como `.deb` y AppImage que sólo hacen de visor LAN. El
bundle trae `src/ui/lan.py`, `src/ui/viewer.py` y la rueda pura de `websockets`; nada de
torch, modelos ni captura. La app arranca `python3 -m src.ui.viewer` con el Python del
sistema (3.10 o más nuevo) y `PYTHONPATH` apuntando a los recursos del bundle.

**Por qué el Python del sistema:** el visor no necesita nada compilado. Empaquetar un
intérprete (como en Windows) sumaría ~40 MB y un runtime que mantener para un proceso que
sólo reenvía mensajes. `python3` está en todas las distros de escritorio.

**Por qué un módulo aparte:** `src.ui.server` importa captura, STT y LLM al cargar. El
visor no usa nada de eso, así que `src.ui.viewer` lo evita y `server.py` reutiliza su
lógica cuando encuentra `viewer.json`. Un test comprueba que importar el visor no carga
torch, numpy ni el servidor.

**Datos:** el sidecar corre en `~/.local/share/com.nubara-talk.app`, así que el enlace va
en `data/lan/viewer.json` dentro de esa carpeta. Sin él, la ventana muestra la ruta.

**Costo aceptado:** Linux no puede ser anfitrión hasta que exista captura del audio del
sistema (PipeWire/PulseAudio). El AppImage depende de glibc 2.35+ (build en Ubuntu 22.04).

---

## ADR-052 — Compartir la pantalla del anfitrión con el visor: JPEG, no video

**Decisión:** el anfitrión puede mandar su pantalla al visor LAN. Es opt-in: un botón
"Compartir pantalla" que sólo aparece si el equipo comparte por LAN, y que hay que
volver a prender en cada arranque. `src/screen/capture.py` captura el monitor principal
con `mss`, lo reduce a 1600 px de lado mayor y lo codifica en JPEG calidad 70, dos veces
por segundo, y sólo manda el frame si la imagen cambió (huella de una miniatura en
grises), más un reenvío cada 10 s. Los frames viajan como mensajes binarios por el mismo
WebSocket TLS del enlace; lo único binario del protocolo son esos JPEG.

**Por qué no video:** el uso es seguir slides, documentos y código de la reunión. Un
códec (H.264/WebRTC) pide encoder por plataforma, otra ruta de red y negociación, para
mover imágenes que casi siempre están quietas. Con JPEG por cambio, una pantalla quieta
no gasta nada y una slide nueva llega en menos de un segundo.

**Visor lento:** cada visor tiene un solo lugar para el frame pendiente; el nuevo pisa al
viejo. Una cola de JPEG crecería sin techo o, con techo, cortaría al visor por lento
(como pasa con los eventos JSON). El último frame queda guardado para el visor que se
conecta tarde.

**Seguridad:** `screen_share` no está en `READ_ONLY`, así que un visor no puede prender
la captura; sólo la ventana local del anfitrión. La ventana local no recibe los frames.
En macOS se pregunta `CGPreflightScreenCaptureAccess` antes de capturar: sin permiso el
sistema no falla, devuelve el fondo sin ventanas, y eso no se puede distinguir después.

**Costo aceptado:** sólo el monitor principal. Sin cursor ni audio de la pantalla. En
Linux no hay anfitrión todavía (ADR-051), así que tampoco se comparte desde ahí. Agrega
`mss` y `Pillow` a las dependencias.

---

## ADR-053 — Linux como plataforma completa: monitor de PulseAudio y Python propio

**Decisión:** Linux deja de ser sólo visor. El `.deb` trae la app entera,
como el instalador de Windows, y Linux puede ser anfitrión.

**Audio del sistema:** `src/audio/pulse.py` lanza `parec` sobre `@DEFAULT_MONITOR@`, el
monitor de la salida por defecto, y le pide float32 mono a 16 kHz. PulseAudio y PipeWire
(por `pipewire-pulse`) lo resuelven igual. Es el mismo modelo que el tap de macOS y el
loopback de Windows: no crea dispositivos ni cambia la salida. `parec` es un proceso
aparte, como el helper Swift, así que no suma dependencias de Python ni bindings de
libpulse. Si `parec` muere al abrir (no hay servidor de sonido), el error se dice al
arrancar y no como pista vacía. El micrófono sigue por PortAudio; los "Monitor of ..." se
tratan como entradas virtuales y se saltean.

**Python propio:** python-build-standalone 3.12 (instalado con `uv python install`),
porque es reubicable y corre desde `/usr/lib/...` sin rutas fijas. Se le instalan torch CPU y `requirements.txt`, igual que en Windows. La app lo
detecta por `sidecar/python/bin/python3` y lo arranca con `PYTHONPATH` en el sidecar.

**Pantalla:** `mss` habla X11. En Wayland no hay captura directa, sólo el portal de
escritorio (diálogo y stream de PipeWire), así que `screen_blocker()` lo detecta por
`XDG_SESSION_TYPE`/`WAYLAND_DISPLAY` y la app explica que hace falta una sesión X11.

**Por qué no seguir con el build sólo visor:** la app completa también es visor cuando
encuentra `viewer.json`, y mantener dos builds de Linux duplica CI y docs. El costo es el
tamaño: ~1 GB instalado en vez de unos pocos MB.

**Costo aceptado:**
- Cambiar de salida en medio de una reunión no se sigue: `@DEFAULT_MONITOR@` se resuelve
  al conectar.
- Pantalla compartida sólo en X11 hasta implementar el portal ScreenCast.
- Sin AppImage por ahora: `linuxdeploy` falla al procesar las librerías del Python
  empaquetado. Sólo Debian/Ubuntu tienen paquete; el `.deb` declara `parec` y
  `libportaudio2`.
- Sólo x86-64.

---

## ADR-054 — El visor puede pedirle respuestas al LLM del anfitrión

**Decisión:** además de leer, el visor LAN puede mandar `ask` y `resumen`. Los atiende el
anfitrión con su configuración de modelos y la respuesta (`answer_start`, los trozos de
`answer_chunk`, `answer` y `answer_saved`) va a todas las ventanas. Así un equipo
liviano hace de visor y el más potente pone el modelo local (ollama en la Mac).

**Qué sigue prohibido:** grabar, compartir la pantalla, guardar modelos, claves,
descargas y precargas. El puente del visor los descarta y el anfitrión cierra la
conexión con 1008 si le llegan igual (`VIEWER_REQUESTS` en `src/ui/lan.py`).

**Respuesta a todas las ventanas:** antes la respuesta terminada volvía sólo a quien la
pidió. Ahora sale por el broadcast, como su comienzo y sus trozos, y cada ventana la
asocia por `req`. Sólo la ventana que hizo el pedido lanza la ampliación automática, o
saldría una por ventana. Si el LLM falla, el error va a quien pidió y las demás
reciben `answer_failed` para sacar la tarjeta que quedó "escribiendo…".

**Sin bloquear al visor:** el anfitrión atiende los pedidos al LLM del visor en tareas
aparte, como los de la ventana local, así el visor puede seguir leyendo y buscando
mientras el modelo escribe. Hacen fila con los del anfitrión (`hub._work`), y un visor
puede tener a lo sumo `MAX_REMOTE_PENDING` (8) en fila.

**Costo aceptado:** quien tenga `viewer.json` puede hacer trabajar al LLM del
anfitrión; con un modelo de API eso gasta crédito. El visor elige entre los modelos
configurados en el anfitrión, pero nunca ve sus claves. Las instrucciones de la reunión
siguen siendo del anfitrión.

## ADR-055 — El modelo local del anfitrión puede mirar su pantalla

**Decisión:** un botón **Explicar pantalla** le pasa al modelo una captura de la pantalla
del anfitrión junto con los últimos 20 renglones de la reunión y, si hay, la pregunta
escrita en la barra. Es la plantilla `pantalla` de `config/prompts.yaml`, con
`alcance: pantalla`. Funciona en el anfitrión y desde el visor LAN, y la respuesta va a
todas las ventanas como cualquier otra (ADR-054).

**Todo en el anfitrión:** el visor sólo manda el pedido. La captura la toma el anfitrión
en el momento, a 2048 px y calidad 85 (`grab_still` en `src/screen/capture.py`). No se
usa el JPEG que viaja al visor: con 1600 px y calidad 70 el texto queda borroso para el
modelo. Así un PC liviano usa el modelo con visión de la Mac (gemma4 en ollama, ~1 s
por respuesta) sin correr uno propio.

**Sólo modelos locales:** la pantalla puede mostrar cualquier cosa: mails, otras
ventanas, claves. La captura se manda únicamente a un modelo `local: true` que vea
imágenes (`providers.ve_imagenes`): ollama lo informa en `/api/show` (`capabilities`
incluye `vision`), y a un servidor local compatible con OpenAI se le cree. Una CLI no
recibe imágenes. Si no hay ninguno listo, el error dice cuál bajar. La captura no se
guarda: la respuesta sí, con lo que se dijo como fragmento.

**El visor no espía:** desde el visor sólo se puede pedir mientras el anfitrión comparte
la pantalla (ADR-052). Si no, que el modelo describa la pantalla sería verla por otro
camino sin que el anfitrión lo sepa. Si el pedido viene del visor no lo dice el mensaje:
lo marca `atender` según el socket, así que un visor no puede hacerse pasar por la
ventana local.

**Proveedores:** `providers.run(..., images=[jpeg])` arma el formato de cada API: `images`
en base64 para ollama, `image_url` con data URL para OpenAI y un bloque `image` para
Anthropic. Anthropic queda listo para cuando haga falta, pero hoy nunca recibe la
pantalla porque no es local.

**Fuera de alcance:** respuestas de pantalla sin botón de ampliar (ampliar no llevaría
la imagen), capturar otro monitor que no sea el principal, y Wayland (ADR-053).

## ADR-056 — La pantalla resuelve el ejercicio de código, en corta y larga

**Decisión:** la plantilla `pantalla` prioriza el ejercicio de programación que se vea
(el challenge de una entrevista técnica): problema, idea, código y complejidad. Si no hay
código, contesta como antes. Igual que `responder` → `ampliar`, tiene
`ampliar_con: pantalla_ampliar`, y la ventana pide la larga sola apenas está la corta.

**Por qué dos tiempos:** en una entrevista hace falta algo que decir enseguida y, mientras
se lo dice, una explicación cuidadosa. La corta corre con `ollama` (`think: false`,
~17 s con una captura en este equipo); la larga con `ollama-razonando` (~53 s), que
revisa la corta contra el enunciado, la corrige si hace falta y agrega casos borde,
pruebas y preguntas de seguimiento. Ollama atiende una generación por vez, así que
lanzarlas juntas retrasaría la corta.

**La larga mira de nuevo:** `pantalla_ampliar` tiene `alcance: pantalla`, así que pasa
por `_pick_vision` y lleva una captura nueva. Esto levanta lo que ADR-055 dejaba fuera de
alcance. Con la captura nueva entra lo que haya aparecido del enunciado mientras tanto.
Las mismas reglas que la corta: sólo modelos locales con visión, y desde el visor sólo
mientras se comparte.

**Sin frases elegidas:** la corta puede salir sin que se haya dicho nada (el enunciado
está en la pantalla). La ventana amplía una respuesta de pantalla aunque no tenga turnos
guardados, y le vuelve a mandar la pregunta original. Las ampliaciones de pantalla sólo
se ofrecen sobre respuestas de pantalla, y las de frases sobre las de frases.


## ADR-057 — La app de macOS se firma con un requisito estable

**Problema:** Tauri firma la app ad-hoc. Una firma ad-hoc tiene como requisito designado
el hash exacto del binario (`designated => cdhash H"…"`), y macOS guarda los permisos de
grabación de pantalla y de audio contra ese requisito. Cada compilación cambia el hash:
para macOS es otra app, el interruptor de Configuración sigue prendido pero ya no aplica,
y compartir la pantalla (ADR-052) vuelve a pedir permiso.

**Decisión:** `scripts/build-mac.sh` compila (con el linker de Xcode: el de las Command
Line Tools de macOS 27 rompe los proc-macro) y vuelve a firmar ad-hoc con
`--identifier com.nubara-talk.app` y el requisito `designated => identifier
"com.nubara-talk.app"`. El permiso se da una vez y sobrevive a las compilaciones.
`--install` además la copia a `/Applications`.

**Costo:** el requisito sólo pide el identificador, así que cualquier programa firmado
con ese identificador heredaría los permisos. Es aceptable en el equipo donde se
desarrolla. Para repartir la app hace falta una identidad de Apple (Developer ID) y
notarizarla; con eso el requisito pasa a ser el del certificado.

**Al cambiar de firma** el permiso viejo no aplica: `tccutil reset ScreenCapture
com.nubara-talk.app`, abrir la app, compartir y concederlo de nuevo. Una sola vez.

## ADR-058 — Se elige qué monitor o ventana se captura

**Problema:** Explicar pantalla (ADR-055) y Compartir pantalla (ADR-052) capturaban
siempre el monitor principal. Con varios monitores, lo que importa suele estar en otro.

**Decisión:** un botón **Pantalla: …** en la barra del anfitrión, también sin reunión
abierta, abre un selector con miniaturas: monitores, ventanas de navegador y otras
ventanas. La elección vale para las dos funciones. Vive en el sidecar, así que el pedido
de un visor usa la misma. El visor no puede listarla ni cambiarla, y no recibe el título
de la ventana elegida.

**Cómo se reconoce cada cosa:** un monitor, por su lugar y tamaño en el escritorio: el
orden en que el sistema los lista cambia. Se guarda en `pantalla.json`, junto a la base.
Una ventana, por su id de CoreGraphics y el nombre de su app; no se guarda, porque el id
no vale después de cerrarla. Al reiniciar se vuelve al último monitor elegido.

**Nunca se cambia por otra:** si se cerró la ventana o se desconectó el monitor, el pedido
falla con `sin_fuente` y se abre el selector. Capturar otra pantalla sería mostrar algo que
nadie eligió. Al cambiar de fuente mientras se comparte se descarta el último cuadro.

**Pestañas:** el sistema sólo conoce ventanas. Una ventana de navegador aparece con el
título de su pestaña activa, y se captura la que esté al frente. Una pestaña de fondo no se
dibuja, así que no se puede capturar; para fijar una se la separa en su propia ventana.

**Fuera de alcance:** ventanas en Windows y Linux (ahí se eligen monitores), y las que
están minimizadas o en otro Space al abrir el selector.
