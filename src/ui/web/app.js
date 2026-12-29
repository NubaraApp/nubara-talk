/** Cara de nubara-talk.
 *
 * Toda la lógica vive en el sidecar de Python; este archivo sólo conecta piezas: recibe
 * los mensajes del WebSocket, se los pasa al componente que corresponde y manda de
 * vuelta lo que el usuario pide. Lo que sabe pintar algo vive en components/.
 */
import { el, h, render } from "./lib/dom.js";
import { createSocket } from "./lib/socket.js";
import { createTranscript } from "./components/transcript.js";
import { createComposer } from "./components/composer.js";
import { createAnswersPanel } from "./components/answers-panel.js";
import { createAnswersZoom } from "./components/answers-zoom.js";
import { createMeetingsScreen } from "./components/meetings.js";
import { createSearchPanel } from "./components/search-panel.js";
import { createSettings } from "./components/settings.js";
import { createModels } from "./components/models.js";
import { createInstructions } from "./components/instructions.js";
import { createSplitter } from "./components/splitter.js";
import { createWorkspaceSections } from "./components/workspace-sections.js";
import { createScreen } from "./components/screen.js";
import { createSourcePicker } from "./components/source-picker.js";
import { setDotState } from "./components/ui/status-dot.js";
import { toast } from "./components/ui/toast.js";
import { minutes } from "./lib/format.js";

const PORT = new URLSearchParams(location.search).get("port") || "8775";
const SPEAKER = { mic: "Yo", sys: "Ellos" };

/** Las que el usuario puede pedir por su cuenta: las que amplían algo ya contestado
 *  cuelgan de una respuesta, las que esperan una pregunta escrita viven en el campo de
 *  la barra, y los pasos internos de otra plantilla no se ofrecen nunca. */
const pickable = (template) =>
  !template.usa_respuesta && !template.usa_pregunta && !template.oculto;

/** Qué plantillas se ofrecen sobre una frase: las que se pueden pedir y no corren sobre
 *  la reunión entera. Un resumen de toda la reunión colgado de una sola frase no querría
 *  decir nada; ese va por el botón de arriba. */
const perTurn = (template) =>
  pickable(template) && template.alcance !== "sesion" && template.alcance !== "pantalla";

const state = {
  running: false,
  lan: false,
  sessionId: null,
  viewing: null, // reunión que se está mirando, si no es la que graba
  // Qué reunión está pintada ahora mismo en la pantalla de reunión. No siempre es la
  // que graba ni la que se pidió: es la que se ve. Todo lo que llega se compara contra
  // esta, y cambiarla limpia la pantalla. Ver `showMeeting`.
  shown: null,
  view: "home",
  section: "conversations",
  // Con qué motor graba, para poder repintar la barra sin esperar otro `state`.
  backend: "",
  // Lo que dice la barra mientras nadie habla, si el vigía avisó. Ver ADR-047.
  silencio: "",
};

// ---------------------------------------------------------------- componentes

const socket = createSocket({
  port: PORT,
  onOpen: () => {
    setDotState(el("status-dot"), "online");
    el("status-text").textContent = "listo";
  },
  onClose: () => {
    // Lo que estaba en cola o escribiéndose se perdió con la conexión: no va a volver.
    answers.dropPending();
    summarizeDone();
    setDotState(el("status-dot"), null);
    el("status-text").textContent = "sin sidecar — reintentando…";
  },
});

const screen = createScreen({
  shareButton: el("share-screen"),
  viewButton: el("view-screen"),
  askButton: el("ask-screen"),
  panel: el("screen-panel"),
  image: el("screen-img"),
  empty: el("screen-empty"),
  age: el("screen-age"),
  sizeButton: el("screen-size"),
  closeButton: el("screen-close"),
  send: (message) => socket.send(message),
  notify: (message) => toast(message),
  onAsk: () => askScreen(),
});

// Qué monitor o ventana se captura. Se puede elegir sin una reunión abierta. Ver ADR-058.
const sourcePicker = createSourcePicker({
  button: el("pick-source"),
  label: el("pick-source-label"),
  dialog: el("source-dialog"),
  body: el("source-body"),
  refresh: el("source-refresh"),
  send: (message) => socket.send(message),
});

const settings = createSettings({
  menu: el("settings"),
  langPreset: el("lang-preset"),
  langPair: el("lang-pair"),
  langMic: el("lang-mic"),
  langSys: el("lang-sys"),
  langDetected: el("lang-detected"),
  translate: el("translate"),
  autoExpand: el("auto-expand"),
  autoSummary: el("auto-summary"),
  inactivity: el("inactivity"),
  theme: el("theme"),
});

// Qué modelo contesta. Vive aparte del resto de los ajustes porque es lo único que
// puede dejar la app sin poder contestar nada, y desde acá se arregla. Ver ADR-044.
const modelos = createModels({
  dialog: el("models-dialog"),
  body: el("models-body"),
  send: (message) => socket.send(message),
});

const instructions = createInstructions({
  box: el("instructions"),
  card: el("instructions-card"),
  counter: el("instructions-counter"),
});

const transcript = createTranscript({
  container: el("transcript"),
  pane: el("transcript-pane"),
  emptyState: el("empty"),
  speakers: SPEAKER,
  onSelectionChange: (selection) => composer.setSelection(selection),
  onAsk: askKeys,
});

const composer = createComposer({
  root: el("composer"),
  chips: el("prompts"),
  recipes: el("recipes"),
  recipesList: el("recipes-list"),
  input: el("ask"),
  send: el("send"),
  selectionChip: el("selection-chip"),
  cli: el("cli"),
  idioma: el("answer-lang"),
  onAsk: (template) => askSelection(template),
  onQuestion: askQuestion,
  onSummarize: () => summarize(),
  onScreen: () => askScreen(),
  onClear: () => transcript.clearSelection(),
});

const answers = createAnswersPanel({
  container: el("answers"),
  counter: el("answers-count"),
  filters: el("answers-filters"),
  emptyHint: el("answers-empty"),
  onAsk: askKeys,
});

createAnswersZoom({
  target: el("answers"),
  smaller: el("answers-zoom-out"),
  larger: el("answers-zoom-in"),
  reset: el("answers-zoom-reset"),
});

const meetings = createMeetingsScreen({
  list: el("meeting-list"),
  empty: el("home-empty"),
  query: el("home-query"),
  liveBanner: el("live-banner"),
  liveText: el("live-text"),
  onOpen: openSession,
  getState: () => state,
});

const search = createSearchPanel({
  input: el("search"),
  results: el("search-results"),
  onlySession: el("only-session"),
  speakers: SPEAKER,
  onSearch: (q, onlySession) =>
    socket.send({ type: "search", q, session_id: onlySession ? currentSession() : null }),
  // Abrir desde la búsqueda es abrir una reunión: mismo camino que desde el listado.
  onOpen: openSession,
});

createSplitter(el("splitter"));

createWorkspaceSections({
  projects: el("project-list"),
  notes: el("note-list"),
  team: el("team-list"),
  archive: el("archive-list"),
});

// ---------------------------------------------------------------- preguntas al LLM

const currentSession = () => state.viewing || state.sessionId;
const myLang = () => settings.myLanguage();

/** Si lo que llega es de la reunión que está pintada. Un resumen tarda minutos y sigue
 *  escribiéndose aunque mientras tanto se arranque otra reunión: sin esto su tarjeta
 *  aparecía dentro de la nueva, que todavía no tiene nada.
 *
 *  Se compara contra `shown` y no contra la reunión abierta porque entre pedir una
 *  reunión y tenerla en pantalla pasan segundos: arrancar la captura carga modelos y
 *  abre el micrófono. En ese hueco lo que llegaba de la anterior se pintaba encima.
 *  Sin `session_id` viaja lo que no es de ninguna reunión —el estado, los avisos—, y eso
 *  pasa siempre. */
const forCurrent = (msg) => !msg.session_id || msg.session_id === state.shown;

function askSelection(template) {
  const { keys } = transcript.selection();
  if (!keys.length) return toast("Elegí al menos una frase.");
  askKeys(template, keys);
}

/** La pregunta escrita a mano. Sin frases elegidas va sobre la reunión: es lo que
 *  espera quien escribe en una barra que dice "preguntá lo que quieras". */
function askQuestion(pregunta) {
  const template = [...templatesById.values()].find((entry) => entry.usa_pregunta);
  if (!template) return toast("No hay ninguna plantilla que reciba preguntas.");
  if (!currentSession()) return toast("Abrí una reunión antes de preguntar.");
  askKeys(template.id, transcript.selection().keys, { pregunta });
}

/** Que el modelo local del anfitrión mire su pantalla. Ver ADR-055.
 *
 * Va con lo último que se dijo, no con lo elegido; si hay algo escrito en la barra, es
 * la pregunta. La captura la toma el anfitrión: desde el visor viaja sólo el pedido. */
function askScreen() {
  const template = [...templatesById.values()].find((entry) => entry.alcance === "pantalla");
  if (!template) return toast("No hay ninguna plantilla para la pantalla.");
  const session = currentSession();
  if (!session) return toast("Abrí una reunión antes de pedirle que mire la pantalla.");
  const problem = screen.askProblem();
  if (problem) return toast(problem);
  const pregunta = composer.takeText();
  const req = nextReq();
  answers.queue({ req, template: template.id, pregunta, fragmento: "Pantalla y lo último que se dijo", keys: [] });
  const sent = socket.send({
    type: "ask",
    req,
    template: template.id,
    cli: composer.cli(),
    idioma: composer.idioma(),
    propio: myLang(),
    session_id: session,
    instrucciones: instructions.value(),
    keys: [],
    pregunta,
  });
  if (!sent) unsent(req);
}

/** Cada pedido al LLM lleva un `req` propio, y el sidecar lo devuelve en todo lo que
 *  manda sobre él: es como se sabe de qué tarjeta es cada cosa cuando hay varios en fila. */
let lastReq = 0;
/** Los pedidos de esta ventana. Las respuestas llegan a todas (anfitrión y visores):
 *  sólo quien la pidió lanza la ampliación, o saldría una por ventana. */
const ownReqs = new Set();
const nextReq = () => {
  const req = `${Date.now().toString(36)}-${++lastReq}`;
  ownReqs.add(req);
  return req;
};

function askKeys(template, keys, extra = {}) {
  // Una pregunta escrita se puede mandar sin selección; una receta, no: sin frases no
  // se sabe sobre qué correría.
  // La ampliación de la pantalla tampoco: va sobre la captura, aunque no se haya dicho
  // nada todavía.
  const pantalla = templatesById.get(template)?.alcance === "pantalla";
  if (!keys.length && !extra.pregunta && !pantalla) return toast("Elegí al menos una frase.");
  const req = nextReq();
  // La tarjeta aparece al pedirla y no cuando el sidecar empieza a escribirla: si está
  // contestando otra, la nueva podía tardar y parecía que no se había pedido nada.
  answers.queue({
    req,
    template,
    parent_id: extra.parent_id || null,
    pregunta: extra.pregunta || "",
    fragmento: transcript.textOf(keys),
    keys,
  });
  // Lo elegido ya viajó: se suelta enseguida para poder elegir otra cosa y pedir de
  // nuevo mientras esta se escribe. La ampliación no lo toca: sale sola, y lo que el
  // usuario esté eligiendo en ese momento es suyo.
  if (!extra.respuesta) {
    transcript.clearSelection();
    window.getSelection()?.removeAllRanges();
  }
  const sent = socket.send({
    type: "ask",
    req,
    template,
    // Ampliar trae su propia CLI desde la plantilla; el desplegable sólo manda cuando
    // el usuario lo tocó a mano.
    cli: extra.respuesta ? null : composer.cli(),
    idioma: composer.idioma(),
    // En qué idioma leo yo. Es lo que usan traducir, explicar y resumir.
    propio: myLang(),
    session_id: currentSession(),
    instrucciones: instructions.value(),
    keys,
    ...extra,
  });
  if (!sent) unsent(req);
}

/** Un pedido que no llegó a salir: sin conexión con el sidecar no hay respuesta que
 *  esperar, así que la tarjeta se va enseguida. */
function unsent(req) {
  answers.dropPending(req);
  ownReqs.delete(req);
  toast("Sin conexión: no se pudo mandar el pedido. Probá de nuevo en un momento.");
}

/** La ampliación de una respuesta, si su plantilla tiene una. */
const expansionOf = (templateId) => templatesById.get(templateId)?.ampliar_con || null;

let templatesById = new Map();

// ---------------------------------------------------------------- mensajes del sidecar

socket
  .on("lan", (msg) => {
    state.lan = true;
    document.body.dataset.lan = "viewer";
    screen.setViewer(true);
    if (!msg.connected) {
      // Se cortó el enlace con el anfitrión: lo que estaba en su fila se canceló allá y
      // no va a volver. Sin esto la tarjeta quedaba "en cola…" para siempre.
      if (answers.dropPending()) toast("Se cortó el enlace con el anfitrión: volvé a pedir lo que estaba en cola.");
      ownReqs.clear();
      setDotState(el("status-dot"), null);
      el("status-text").textContent = msg.message || "Conectando al anfitrión LAN…";
    }
  })
  .on("state", onState)
  .on("screen", (msg) => screen.onScreen(msg))
  .on("screen_sources", (msg) => sourcePicker.setSources(msg))
  .on("screen_source", (msg) => sourcePicker.setCurrent(msg.source))
  .onBinary((blob) => screen.onFrame(blob))
  .on("answer_saved", (msg) => {
    if (state.lan && forCurrent(msg)) socket.send({ type: "answers", session_id: msg.session_id });
  })
  .on("status", (msg) => {
    if (forCurrent(msg)) el("status-text").textContent = msg.message;
  })
  .on("segment", (msg) => forCurrent(msg) && transcript.upsert(msg))
  .on("translation", (msg) => forCurrent(msg) && transcript.setTranslation(msg))
  .on("prompts", onPrompts)
  // El motor fijó el idioma de una pista que estaba en detectar.
  .on("language", (msg) => settings.setDetected(msg.track, msg.lang))
  .on("answers", (msg) => forCurrent(msg) && answers.load(msg.rows))
  .on("sessions", (msg) => {
    meetings.setSessions(msg.rows);
    paintTitle();
  })
  .on("transcript", (msg) => {
    // La reunión que graba no cuenta como "otra que se está mirando": si quedara en
    // `viewing`, lo que se diga a partir de ahora llegaría marcado como ajeno y no se
    // pintaría. Volver a ella es recargarla, no dejar de seguirla.
    state.viewing = state.running && msg.session_id === state.sessionId ? null : msg.session_id;
    // Antes que cargar nada: si esta transcripción no es la que está pintada —se pidió
    // una reunión y mientras tanto arrancó otra—, lo de la otra se va ahora.
    showMeeting(msg.session_id);
    transcript.load(msg.rows);
    setView("meeting");
    paintTitle();
  })
  .on("search_result", (msg) => search.show(msg.rows))
  .on("answer_start", (msg) => forCurrent(msg) && answers.start(msg))
  .on("answer_chunk", (msg) => forCurrent(msg) && answers.chunk(msg))
  .on("answer", onAnswer)
  .on("answer_failed", (msg) => answers.dropPending(msg.req))
  .on("aviso", (msg) => toast(msg.message))
  .on("escuchando", onEscuchando)
  .on("inactividad", onInactividad)
  .on("modelos", (msg) => modelos.setCatalog(msg))
  .on("modelo_progreso", (msg) => modelos.progress(msg))
  .on("modelo_prueba", (msg) => modelos.testResult(msg))
  .on("modelos_disponibles", (msg) => modelos.availableModels(msg))
  .on("modelo_cargado", (msg) => modelos.loaded(msg))
  .on("error", (msg) => {
    // Sólo se va la tarjeta del pedido que falló: un error de otra cosa —bajar un
    // modelo, buscar— no tiene por qué llevarse lo que se está escribiendo.
    if (msg.req) {
      answers.dropPending(msg.req);
      ownReqs.delete(msg.req);
    }
    if (!msg.req || msg.req === summarizeReq) summarizeDone();
    // Si el error llegó mientras arrancaba la reunión, la barra sigue diciendo
    // "arrancando…" y parece colgada. El estado real lo sabe `state`. Un audio trabado
    // no se arregla desde acá, así que queda escrito aunque el toast se vaya.
    if (!state.running) {
      el("status-text").textContent =
        msg.code === "audio_trabado" ? "audio trabado — reiniciá la app" : "listo";
    }
    toast(msg.message);
    // Sin ningún modelo listo no alcanza con avisar: el panel es donde se baja el que
    // falta, se prende el servidor o se conecta otro. Se abre solo.
    if (msg.code === "sin_modelo" || msg.code === "sin_clave") modelos.open();
    // Se cerró la ventana elegida o se desconectó el monitor: se elige otra ahí mismo.
    if (msg.code === "sin_fuente") sourcePicker.open();
  });

function onPrompts(msg) {
  templatesById = new Map(msg.templates.map((template) => [template.id, template]));
  const forTurns = msg.templates.filter(perTurn);
  transcript.setTemplates(forTurns);
  composer.setTemplates(forTurns);
  composer.setRecipes(msg.templates.filter(pickable));
  composer.setClis(msg.clis);
  answers.setTemplates(msg.templates);
  screen.setAskAvailable(msg.templates.some((template) => template.alcance === "pantalla"));
}

function onAnswer(msg) {
  // Un resumen que terminó después de que se abrió otra reunión ya está guardado en la
  // suya: vuelve al abrirla, y acá no pinta nada.
  const mine = ownReqs.delete(msg.req);
  if (!forCurrent(msg)) return summarizeDone(msg.session_id);
  const card = answers.finish(msg);
  summarizeDone(msg.session_id);

  // La ampliación arranca sola apenas está la corta. No se lanzan las dos a la vez a
  // propósito: ollama atiende una generación por vez, así que pedir la larga en paralelo
  // retrasaría justo la que se quiere leer ya. Y la larga necesita la corta como entrada.
  // Mientras se lee la de arriba, la de abajo se está escribiendo.
  const next = msg.parent_id || !mine ? null : expansionOf(msg.template);
  const keys = card.keys();
  // La de la pantalla se amplía aunque no se haya dicho nada: lo que importa es la
  // captura, y la pregunta viaja de nuevo porque sin frases es lo único que la guía.
  const pantalla = templatesById.get(msg.template)?.alcance === "pantalla";
  if (next && settings.autoExpand() && (keys.length || pantalla)) {
    askKeys(next, keys, {
      respuesta: msg.text,
      parent_id: msg.id || null,
      ...(pantalla ? { pregunta: msg.pregunta || "" } : {}),
    });
  }
}

function onState(msg) {
  // Que la captura pasó de estar corriendo a no estarlo. De acá sale el resumen
  // automático: da igual quién paró —el botón o el vigía por inactividad—.
  const paro = state.running && !msg.running;
  state.running = msg.running;
  state.sessionId = msg.session_id;
  state.backend = msg.backend || state.backend;
  screen.onState(msg);
  if (msg.source) sourcePicker.setCurrent(msg.source);
  // La reunión que arranca es la que se pasa a ver, y con eso se limpia lo que hubiera
  // quedado de la anterior mientras se cargaban los modelos y se abría el micrófono.
  if (state.running) {
    state.viewing = null;
    showMeeting(msg.session_id);
    if (state.lan) setView("meeting");
  }
  // El silencio es de la reunión que grababa: parada o recién arrancada, no vale más.
  state.silencio = "";

  paintToggle();
  setDotState(el("status-dot"), state.running ? "recording" : "online");
  paintStatus();
  paintEmptyState();
  paintTitle();

  // Arrancar crea una sesión y parar le pone el final: en los dos casos el listado que
  // hay en pantalla quedó viejo.
  socket.send({ type: "sessions" });
  meetings.refresh();

  if (msg.snapshot && (state.running || state.shown)) {
    socket.send({ type: "transcript", session_id: state.running ? msg.session_id : state.shown });
  }
  if (paro && !msg.snapshot && !state.lan) autoSummarize(msg.session_id);
}

/** La barra de estado mientras se graba. Fuera de la captura la escriben los `status`
 *  del sidecar, que dicen algo más concreto que "listo". */
function paintStatus() {
  if (!state.running) return void (el("status-text").textContent = state.lan ? "visor LAN conectado" : "listo");
  el("status-text").textContent = state.silencio || `grabando ${state.lan ? "en anfitrión LAN" : state.backend || ""}`;
}

// ------------------------------------------------------- la sesión que quedó abierta

/** El micrófono abierto no se ve. Cada tanto el sidecar recuerda que sigue ahí. */
function onEscuchando(msg) {
  if (msg.session_id !== state.sessionId) return;
  toast(
    `Seguís grabando hace ${minutes(msg.abierta_s)}. Si la reunión ya terminó, dale a Parar.`,
  );
}

/** El silencio largo: primero se avisa, y si sigue, el sidecar para la reunión solo.
 *  Acá no se para nada —eso llega como `state`—; lo que se hace es decirlo. */
function onInactividad(msg) {
  if (msg.session_id !== state.sessionId) return;
  if (msg.estado === "aviso") {
    state.silencio = `sin voz hace ${minutes(msg.silencio_s)} · para sola en ${minutes(
      msg.restante_s,
    )}`;
    toast(
      `Nadie habla hace ${minutes(msg.silencio_s)}. La reunión se para sola en ` +
        `${minutes(msg.restante_s)} si sigue así.`,
    );
  } else if (msg.estado === "parando") {
    state.silencio = "";
    toast(`Reunión parada sola: ${minutes(msg.silencio_s)} sin que nadie hablara.`);
  } else {
    state.silencio = "";
  }
  paintStatus();
}

// ---------------------------------------------------------------- vistas y controles

function setView(next) {
  state.view = next;
  document.body.dataset.view = next;
  paintToggle();
}

/** Las áreas organizan el trabajo alrededor de las reuniones. Conversaciones conserva
 * exactamente el listado que alimenta el sidecar; las otras áreas viven en local. */
function setSection(next) {
  state.section = next;
  document.querySelectorAll("[data-section-panel]").forEach((panel) =>
    panel.classList.toggle("hidden", panel.dataset.sectionPanel !== next),
  );
  document.querySelectorAll("[data-section-link]").forEach((link) =>
    link.setAttribute("aria-current", link.dataset.sectionLink === next ? "page" : "false"),
  );
}

/** El botón grande hace una sola cosa por vez; el texto dice cuál. */
function paintToggle() {
  const button = el("toggle");
  button.textContent = state.running ? "Parar" : state.view === "home" ? "Nueva reunión" : "Empezar";
  button.dataset.variant = state.running ? "destructive" : "primary";
}

/** Nombre de la reunión abierta, en la barra de arriba. Vale para saber dónde se está. */
function paintTitle() {
  const name = meetings.nameOf(currentSession());
  el("meeting-title").textContent = name || (state.running ? "Reunión en curso" : "");
}

function paintEmptyState() {
  el("empty-title").textContent = state.running ? "Escuchando…" : "Nada todavía.";
  render(
    el("empty-hint"),
    state.running
      ? ["Lo que se diga aparece acá, cada pista de su lado."]
      : state.lan ? ["La captura se inicia desde el anfitrión."]
        : ["Dale a ", h("b", { text: "Empezar" }), " para grabar esta reunión."],
  );
}

/** Deja la pantalla de la reunión en blanco.
 *
 * Todo lo que se ve dentro —frases, respuestas, el botón de resumen— es de una reunión
 * sola. Cambiar de reunión sin pasar por acá dejaba mezclado lo de la anterior: cada
 * lugar que cambiaba de sesión limpiaba una parte distinta. Ahora hay uno solo.
 */
function resetMeetingView() {
  transcript.clear();
  answers.clear();
  // Los resultados de la búsqueda son frases de una reunión y viven en la misma
  // columna que las respuestas: dejarlos era dejar media pantalla de la anterior.
  search.clear();
  summarizeDone();
}

/** Pinta la reunión `id` y nada de otra.
 *
 * Es la única puerta por la que cambia lo que se ve. Antes cada camino —arrancar, abrir
 * del listado, volver a la que graba— limpiaba por su cuenta, y el que no limpiaba
 * dejaba las respuestas de la anterior: `state` llega segundos después de arrancar, y en
 * ese hueco todavía se pintaba lo viejo. Ahora limpiar es consecuencia de cambiar de
 * reunión, no algo que cada camino tiene que acordarse de hacer.
 */
function showMeeting(id) {
  if (state.shown === id) return;
  state.shown = id;
  resetMeetingView();
}

/** Abre una reunión. Siempre se recarga de la base, también la que se está grabando: sus
 *  frases están guardadas, y así el camino es uno solo para todas. */
function openSession(id) {
  // Reabrir la misma reunión igual la recarga: lo que llega reemplaza lo que hay.
  resetMeetingView();
  state.shown = id;
  setView("meeting");
  paintTitle();
  socket.send({ type: "transcript", session_id: id });
}

el("toggle").onclick = () => {
  if (state.running) return socket.send({ type: "stop" });
  // Una reunión nueva empieza vacía: lo que hubiera en pantalla era de la anterior.
  // Hasta que el sidecar diga qué reunión creó, la pantalla no es de ninguna: lo que
  // siga llegando de la anterior se descarta en vez de pintarse acá.
  state.sessionId = null;
  state.viewing = null;
  showMeeting(null);
  paintTitle();
  // Lo detectado vale para una reunión sola: en la que arranca todavía no se sabe nada.
  settings.clearDetected();
  setView("meeting");
  el("status-text").textContent = "arrancando…";
  socket.send({
    type: "start",
    lang_mic: settings.langMic(),
    lang_sys: settings.langSys(),
    traducir: settings.translate(),
    sys_device: settings.sysDevice(),
    // Cuánto silencio para la reunión sola. Va en el arranque porque el vigía vive del
    // lado del sidecar: si la ventana se cierra, la reunión igual se corta. Ver ADR-047.
    inactividad_s: settings.inactivitySeconds(),
  });
};

el("back").onclick = () => {
  setView("home");
  // El listado trae el conteo de segmentos y el título que puso el resumen; los dos
  // cambian mientras uno está adentro de la reunión.
  socket.send({ type: "sessions" });
};

el("live-open").onclick = () => openSession(state.sessionId);

el("open-models").onclick = () => {
  el("settings").open = false;
  modelos.open();
};

document.querySelectorAll("[data-section-link]").forEach((link) => {
  link.addEventListener("click", () => {
    setSection(link.dataset.sectionLink);
    setView("home");
    if (link.dataset.sectionLink === "conversations") {
      socket.send({ type: "sessions" });
      meetings.refresh();
    }
  });
});

// La acción más común en una reunión es responder a lo último que se dijo. Un clic.
el("reply-last").onclick = () => {
  if (!transcript.selectLast()) return toast("Todavía no se dijo nada.");
  composer.trigger();
};

// El resumen es lo que se pide al final: manda la conversación entera, no la selección.
let summarizing = null; // reunión cuyo resumen se está escribiendo, si hay alguno
let summarizeReq = null;

function summarize(session = currentSession()) {
  if (!session) return toast("No hay ninguna reunión abierta para resumir.");
  summarizing = session;
  summarizeReq = nextReq();
  el("summarize").disabled = true;
  el("summarize").textContent = "Resumiendo…";
  // El resumen también hace fila detrás de lo que esté escribiendo el LLM.
  answers.queue({ req: summarizeReq, template: "resumen_reunion", fragmento: "Reunión entera" });
  socket.send({
    type: "resumen",
    req: summarizeReq,
    session_id: session,
    idioma: composer.idioma(),
    propio: myLang(),
    instrucciones: instructions.value(),
  });
}

el("summarize").onclick = () => summarize();

/** El resumen que sale solo apenas se para la reunión. Ver ADR-048.
 *
 * Pararla es el final de la reunión: pedir después el resumen a mano es un paso que
 * siempre se da, y darlo tarde cuesta —el resumen tarda minutos, y arrancan justo cuando
 * uno cerró la ventana—. Se puede apagar en Ajustes.
 *
 * No se pide si la pantalla ya está mirando otra reunión —el resumen se pintaría dentro
 * de la que no es—, si ya hay uno escribiéndose, o si no se transcribió nada: sobre una
 * reunión vacía el sidecar sólo devuelve un error.
 */
function autoSummarize(session) {
  if (!settings.autoSummary() || !session) return;
  if (state.shown !== session || summarizing) return;
  if (!transcript.count()) return;
  summarize(session);
}

/** Devuelve el botón a su sitio. Con `session`, sólo si es la reunión que se resumía:
 *  una respuesta cualquiera que vuelve no tiene por qué desarmar el resumen en curso. */
function summarizeDone(session) {
  if (session && summarizing && session !== summarizing) return;
  summarizing = null;
  summarizeReq = null;
  el("summarize").disabled = false;
  el("summarize").textContent = "Resumen";
}

document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") composer.trigger();
  // ⌘K deja el cursor en la barra: preguntar algo no debería costar buscar el campo
  // con el mouse en medio de una reunión.
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    composer.focus();
  }
  if (event.key === "Escape") transcript.clearSelection();
});

// Lo primero que se ve es la lista de reuniones, no una transcripción vacía: al abrir la
// app uno viene a retomar algo que ya pasó o a arrancar algo nuevo, y las dos cosas
// están acá.
paintEmptyState();
setSection(state.section);
setView("home");
socket.connect();
