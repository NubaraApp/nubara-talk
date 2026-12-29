"""Sidecar de la UI — F5.

Un servidor WebSocket en 127.0.0.1 que expone lo que ya existe: captura, VAD, STT,
traducción, búsqueda FTS5 y el puente al LLM. La ventana es sólo la cara; toda la
lógica sigue viviendo en los módulos de F0 a F4.

La ventana se conecta por loopback. El enlace LAN cifrado es opcional.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import sqlite3
import ssl
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import websockets
from websockets.asyncio.server import ServerConnection, serve

from src.audio.base import Track
from src.audio.devices import default_input_device
from src.audio.factory import TAP, make_source
from src.llm import bridge, keys, models, providers
from src.llm.paths import ensure_path
from src.llm.prompts import Config as PromptConfig
from src.llm.prompts import load as load_prompts
from src.screen.capture import ScreenShare, grab_still, screen_blocker
from src.screen.sources import Source, SourceGone, list_sources
from src.store.db import (
    DEFAULT_DB_PATH,
    answers_for_session,
    connect,
    create_session,
    end_session,
    save_answer,
    search,
    set_session_title,
    transcript,
    update_translation,
)
from src.stt.engine import Result, TranscriptionEngine, default_backend
from src.stt.pipeline import SessionWriter, TrackPipeline
from src.stt.vad import TurnDetector
from src.ui.lan import (
    LAN_DIR,
    LOCAL_ORIGINS,
    REMOTE_ACTIONS,
    VIEWER_REQUESTS,
    SHARED_EVENTS,
    host_options,
    load_pairing,
)
from src.ui.viewer import serve_window, watch_parent

log = logging.getLogger(__name__)


# Cuánto se espera a cada paso del audio antes de dar la captura por trabada. Abrir un
# stream cuesta decenas de milisegundos y arrancarlo un par de décimas; lo único que
# legítimamente tarda es el permiso de micrófono, que lo contesta una persona.
AUDIO_LIMITE = 30.0
AUDIO_AVISO = 6.0

# El vigía de la sesión abierta. Ver ADR-047.
#   VIGILANCIA_S: cada cuánto mira. Chico, porque de esto sale el reloj del silencio.
#   RECORDATORIO_S: cada cuánto recuerda que el micrófono sigue abierto aunque se hable.
#   INACTIVIDAD_S: silencio que para la reunión sola, si la ventana no pide otro.
VIGILANCIA_S = 15.0
RECORDATORIO_S = 30 * 60.0
INACTIVIDAD_S = 20 * 60.0


class AudioTrabado(RuntimeError):
    """Un paso de la captura no volvió. No se arregla solo: hay que reiniciar."""

    code = "audio_trabado"


def con_limite(
    paso: str,
    fn: Any,
    segundos: float = AUDIO_LIMITE,
    aviso: Any = None,
    aviso_a: float = AUDIO_AVISO,
) -> Any:
    """Corre un paso del audio en un hilo aparte y no lo espera para siempre.

    CoreAudio se traba cada tanto adentro de `Pa_StartStream`: el hilo queda esperando
    un mutex del HAL que no se suelta nunca. Antes eso dejaba la ventana en
    "arrancando…" sin error, sin estado y sin forma de saber si seguía viva. Un hilo
    trabado ahí adentro no se puede matar, así que se lo abandona y se avisa. Ver
    ADR-045.
    """
    caja: list[Any] = []
    fallo: list[BaseException] = []

    def correr() -> None:
        try:
            caja.append(fn())
        except BaseException as exc:  # noqa: BLE001 — se re-lanza en el hilo que espera
            fallo.append(exc)

    hilo = threading.Thread(target=correr, name=f"audio-{paso}", daemon=True)
    hilo.start()
    hilo.join(aviso_a)
    if hilo.is_alive():
        # Lo más común que tarda acá es el permiso de micrófono: macOS lo pregunta una
        # sola vez y hasta que no se conteste, arrancar el stream no vuelve.
        if aviso is not None:
            aviso()
        hilo.join(max(0.0, segundos - aviso_a))
    if hilo.is_alive():
        raise AudioTrabado(
            f"{paso}: no volvió en {segundos:.0f} s. CoreAudio quedó trabado.\n"
            "  Cerrá y volvé a abrir Nubara Talk.\n"
            "  Si vuelve a pasar, reiniciá el audio del sistema: sudo killall coreaudiod"
        )
    if fallo:
        raise fallo[0]
    return caja[0] if caja else None

HOST = "127.0.0.1"
PORT = 8775
WEB_ROOT = Path(__file__).with_name("web")

SPEAKER = {"mic": "Yo", "sys": "Ellos"}

# Las plantillas están escritas en español, así que el nombre del idioma también.
LANG_NAMES = {
    "en": "inglés",
    "es": "español",
    "pt": "portugués",
    "fr": "francés",
    "de": "alemán",
    "it": "italiano",
    "ca": "catalán",
    "nl": "neerlandés",
}


# Lo que el usuario escribe en el cuadro de instrucciones entra en cada prompt. Se
# recorta: un prompt gigante hace lento al modelo y no mejora la respuesta.
MAX_INSTRUCCIONES = 2000


def plazo(value: Any, default: float) -> float:
    """Un plazo en segundos que viene de la ventana. Lo que no sea número usa el de casa."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, n)


def format_instructions(text: str | None) -> str:
    """Prepara el bloque de instrucciones, o devuelve vacío.

    Va formateado desde acá y no desde la plantilla para que, sin instrucciones, el
    prompt no arranque con un encabezado colgando de una sección vacía.
    """
    clean = (text or "").strip()[:MAX_INSTRUCCIONES]
    if not clean:
        return ""
    return f"Quien te pregunta te da este contexto y estas instrucciones:\n{clean}\n"


# La transcripción entera no entra de una en el contexto del modelo. Se corta en tramos,
# se resume cada uno y después se resume el conjunto. El corte se mide en caracteres
# porque es lo único que se puede contar sin cargar acá el tokenizador del modelo.
MAX_CHARS_TRAMO = 6000

_PUNCT = str.maketrans("", "", ".,;:!?¿¡\"'()[]…-—")


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def _norm(text: str) -> str:
    return " ".join(text.lower().translate(_PUNCT).split())


def _same_phrase(a: str, b: str) -> bool:
    """Si dos textos ya normalizados son la misma frase.

    No es igualdad a secas porque las dos pistas transcriben el mismo audio con errores
    distintos, y porque una suele quedar cortada antes que la otra.
    """
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 12 and short in long_


def dedup_turns(rows: list[sqlite3.Row], window: float = 2.5) -> list[sqlite3.Row]:
    """Saca el eco entre pistas.

    El micrófono levanta también lo que suena por los parlantes, así que la misma frase
    suele aparecer en `mic` y en `sys` con menos de un segundo de diferencia. Mandarla
    dos veces al resumen no sólo gasta contexto: el modelo la lee como si se hubiera
    dicho dos veces. Ante un duplicado gana `sys`, que es la fuente sin ruido de sala.
    """
    kept: list[sqlite3.Row] = []
    for row in rows:
        norm = _norm(row["text"] or "")
        if not norm:
            continue
        dup = None
        for other in reversed(kept):
            if row["t_start"] - other["t_start"] > window:
                break
            if _same_phrase(norm, _norm(other["text"] or "")):
                dup = other
                break
        if dup is None:
            kept.append(row)
        elif dup["track"] == "mic" and row["track"] == "sys":
            kept[kept.index(dup)] = row
    return kept


# Un título que no entra en el panel no sirve de título.
MAX_TITULO = 80

_PREFIJOS_TITULO = ("título:", "titulo:", "title:")


def clean_title(text: str) -> str:
    """Deja un renglón limpio con el título.

    Se le pide al modelo un título solo, en un renglón y sin comillas, y aun así vuelve
    a veces entre comillas, con `Título:` adelante o con un párrafo de yapa debajo.
    """
    line = ""
    for raw in (text or "").splitlines():
        # Un título no necesita markdown; sacarlo entero evita quedarse con los `**`
        # sueltos cuando el modelo escribe `**Título:** "..."`.
        candidate = raw.replace("*", "").replace("#", "").strip()
        if candidate:
            line = candidate
            break
    lowered = line.lower()
    for prefijo in _PREFIJOS_TITULO:
        if lowered.startswith(prefijo):
            line = line[len(prefijo) :].strip()
            break
    # De a un carácter y no con un solo `strip`: el modelo cierra con `".` y con un
    # `strip` de comillas el punto de atrás tapa a la comilla.
    line = line.strip()
    while line and line[-1] in '."\'“”»':
        line = line[:-1].rstrip()
    while line and line[0] in '"\'“”«':
        line = line[1:].lstrip()
    return line[:MAX_TITULO].strip()


def chunk_lines(lines: list[str], limit: int = MAX_CHARS_TRAMO) -> list[str]:
    """Agrupa renglones en tramos de a lo sumo `limit` caracteres, sin partir renglones."""
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) + 1 > limit:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


# La pantalla (ADR-055). Cuántos renglones de lo último que se dijo van con la captura,
# qué se pregunta si no se escribió nada, y qué se contesta cuando no se puede.
PANTALLA_RENGLONES = 20
PREGUNTA_PANTALLA = (
    "Si hay un ejercicio o challenge de código, resolverlo. Si no, explicar qué se ve, "
    "qué es lo importante y qué convendría decir o hacer ahora."
)
PANTALLA_NO_COMPARTIDA = (
    "El anfitrión no está compartiendo la pantalla. Para que el modelo la mire desde el "
    "visor, primero hay que compartirla desde el anfitrión."
)
SIN_MODELO_QUE_VE = (
    "Ningún modelo local que vea imágenes está listo. La captura de pantalla sólo se le "
    "manda a un modelo local, para que no salga de la máquina: bajá uno con visión "
    "(gemma4, qwen2.5vl, llava) en Ajustes ▸ Modelos."
)


def answer_language(
    rows: list[sqlite3.Row], asked: str | None, policy: str, propio: str
) -> str:
    """En qué idioma tiene que contestar el LLM.

    Depende de la acción, no sólo del fragmento. Responderle a alguien va en el idioma
    en que habló; traducir, explicar o resumir van en el idioma en que yo leo —
    traducir al mismo idioma del original no traduce nada. Cada plantilla declara cuál
    de los dos quiere en `config/prompts.yaml`.
    """
    if asked and asked != "auto":
        return asked
    if policy != "fragmento":
        return propio or "español"

    votes: dict[str, int] = {}
    for row in rows:
        code = (row["lang"] or "").lower()
        if code:
            votes[code] = votes.get(code, 0) + 1
    if not votes:
        return propio or "español"
    winner = max(votes, key=lambda code: votes[code])
    return LANG_NAMES.get(winner, winner)


class Hub:
    """El estado de la app. Una sola sesión de captura por vez."""

    def __init__(self, db: Path, config: Path | None = None) -> None:
        self._db_path = db
        self._conn = connect(db)
        # Lanzada desde el Finder, la app hereda el PATH de launchd y no ve `ollama` ni
        # `claude` aunque estén instalados. Se arregla una vez, acá. Ver ADR-043.
        ensure_path()
        self._config_path = Path(config) if config else None
        self._prompts: PromptConfig = load_prompts(config) if config else load_prompts()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[Client] = set()
        # Por qué no se pudo abrir el socket LAN del anfitrión, si falló. Ver ADR-049.
        self.lan_error = ""
        # Si este equipo comparte por LAN (abrió el socket de pair.json). Compartir la
        # pantalla sólo tiene sentido así. Ver ADR-052.
        self.lan_host = False
        self._screen: ScreenShare | None = None
        self._screen_frame: bytes | None = None
        self._screen_lock = threading.RLock()
        # Qué se captura, para el modelo y para el visor. None es el monitor principal.
        # Las opciones son las del último listado: sólo se elige algo de ahí. Ver ADR-058.
        self._source_path = Path(db).parent / "pantalla.json"
        self._screen_source: Source | None = self._load_source()
        self._screen_options: dict[str, Source] = {}
        self._outbox: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        # Un solo pedido pesado por vez. Los mensajes se atienden en paralelo para que
        # "parar" no se quede esperando a un resumen, pero el LLM y la base siguen
        # atendiendo de a uno.
        self._work: asyncio.Lock | None = None

        self._lock = threading.Lock()
        self._engine: TranscriptionEngine | None = None
        self._sources: list[Any] = []
        self._pipelines: list[TrackPipeline] = []
        self._trad = None
        self._trad_conn: sqlite3.Connection | None = None
        # Si mi pista quedó en "detectar", el destino del subtitulado se corrige solo
        # cuando el motor fija el idioma. Ver ADR-041.
        self._trad_auto = False
        self._session_id: str | None = None
        self._writer: SessionWriter | None = None
        self._running = False
        self._stopping = False
        # Si un paso del audio quedó trabado, el hilo abandonado nunca suelta `_lock`:
        # sin esto el siguiente intento se colgaría también, y en silencio.
        self._audio_trabado = False

        # El vigía de la sesión abierta: avisa que se sigue escuchando y para la reunión
        # cuando hace rato que nadie habla. Ver ADR-047.
        self._last_voice = 0.0
        self._vigia_stop: threading.Event | None = None

        # El modelo tarda en cargar. Se carga una vez y se reusa entre sesiones.
        self._translator = None

    # ------------------------------------------------------------------ salida

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._work = asyncio.Lock()

    def emit(self, kind: str, **payload: Any) -> None:
        """Encola un mensaje para todos los clientes. Seguro desde cualquier hilo."""
        message = json.dumps({"type": kind, **payload})
        loop = self._loop
        if loop is None:
            return
        loop.call_soon_threadsafe(self._outbox.put_nowait, (kind, message))

    async def pump(self) -> None:
        while True:
            kind, message = await self._outbox.get()
            for client in list(self._clients):
                if client.remote and kind not in SHARED_EVENTS:
                    continue
                try:
                    client.events.put_nowait(message)
                except asyncio.QueueFull:
                    self._clients.discard(client)
                    asyncio.create_task(client.socket.close(1013, "Cliente lento"))

    # ------------------------------------------------------------------ pantalla

    @property
    def screen_sharing(self) -> bool:
        return self._screen is not None and self._screen.running

    def set_screen_share(self, on: bool) -> None:
        """Prende o apaga el envío de la pantalla a los visores. Bloquea: va en un hilo."""
        with self._screen_lock:
            self._set_screen_share(on)

    def _set_screen_share(self, on: bool) -> None:
        if on and not self.screen_sharing:
            if not self.lan_host:
                raise RuntimeError(
                    "Compartir la pantalla necesita el enlace LAN activo en este equipo (pair.json)."
                )
            problem = screen_blocker()
            if problem:
                raise RuntimeError(problem)
            self._start_share()
        elif not on and self._screen is not None:
            self._screen.stop()
            self._screen = None
            self._screen_frame = None
        self.emit("screen", sharing=self.screen_sharing)

    def _start_share(self) -> None:
        # Cada captura entrega con su propia identidad: un cuadro o un error que llega
        # tarde de la fuente anterior no puede colarse en la nueva.
        share = ScreenShare(
            lambda jpeg: self._frame_from_thread(share, jpeg),
            lambda message: self._screen_failed(share, message),
            source=self._screen_source,
        )
        self._screen = share
        share.start()

    # Qué se captura (ADR-058).

    def _load_source(self) -> Source | None:
        try:
            saved = json.loads(self._source_path.read_text(encoding="utf-8"))
            valor = tuple(int(n) for n in saved["valor"])
            return Source("monitor", valor, str(saved["nombre"])) if len(valor) == 4 else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("no se pudo leer %s; se usa el monitor principal", self._source_path)
            return None

    def screen_source(self) -> dict[str, str]:
        if self._screen_source is not None:
            return self._screen_source.public()
        return {"id": "", "tipo": "monitor", "nombre": "Monitor principal", "app": ""}

    def screen_sources(self) -> dict[str, Any]:
        """Lo que se puede elegir, con miniaturas. Bloquea: va en un hilo."""
        problem = screen_blocker()
        if problem:
            raise RuntimeError(problem)
        rows = list_sources()
        self._screen_options = {
            row["id"]: Source(
                row["tipo"], tuple(int(n) for n in row["id"].split(":", 1)[1].split(",")),
                row["nombre"], row["app"],
            )
            for row in rows
        }
        return {"rows": rows, "source": self.screen_source()}

    def set_screen_source(self, source_id: str) -> None:
        """Cambia qué se captura. Si se está compartiendo, el visor pasa a ver eso."""
        source = self._screen_options.get(source_id)
        if source is None:
            raise SourceGone("Esa pantalla o ventana ya no está en la lista. Actualizala y elegí de nuevo.")
        with self._screen_lock:
            sharing = self.screen_sharing
            if sharing and self._screen is not None:
                self._screen.stop()
            self._screen_source = source
            self._screen_frame = None
            if sharing:
                self._start_share()
        # Una ventana no se guarda: su id no significa nada después de cerrarla.
        if source.tipo == "monitor":
            try:
                self._source_path.write_text(
                    json.dumps({"valor": source.valor, "nombre": source.nombre}), encoding="utf-8"
                )
            except OSError:
                log.warning("no se pudo guardar la pantalla elegida", exc_info=True)
        # No está en SHARED_EVENTS: el título de una ventana no le llega al visor.
        self.emit("screen_source", source=self.screen_source())

    def _frame_from_thread(self, share: ScreenShare, jpeg: bytes) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._push_frame, share, jpeg)

    def _push_frame(self, share: ScreenShare, jpeg: bytes) -> None:
        if self._screen is not share:
            return  # llegó tarde, después de apagar o de cambiar de fuente
        self._screen_frame = jpeg
        for client in self._clients:
            if client.remote:
                client.offer_frame(jpeg)

    def _screen_failed(self, share: ScreenShare, message: str) -> None:
        def failed() -> None:
            if self._screen is not share:
                return
            self._screen = None
            self._screen_frame = None
            self.emit("screen", sharing=False, error=message)

        if self._loop is not None:
            self._loop.call_soon_threadsafe(failed)

    # ------------------------------------------------------------------ captura

    def _on_result(self, result: Result) -> None:
        turn = result.turn
        # De acá sale el reloj del silencio: llega un resultado sólo cuando alguien
        # habló. El parcial también cuenta —hablar sigue siendo hablar aunque la frase
        # no haya cerrado todavía—.
        self._last_voice = time.monotonic()
        # Va con la sesión a cuestas: la ventana puede estar mirando una reunión vieja
        # mientras esta graba, y ahí lo que se dice ahora no tiene que pintarse.
        if self._writer is not None:
            self._writer(result)
        self.emit(
            "segment",
            session_id=self._session_id,
            track=turn.track,
            turn_index=turn.index,
            t_start=turn.t_start,
            t_end=turn.t_end,
            text=result.text,
            lang=result.lang,
            final=turn.kind == "final",
            latency=result.latency,
        )
        if self._trad is not None:
            self._trad.submit(result)

    def _on_language(self, track: str, lang: str) -> None:
        """El motor fijó el idioma de una pista que estaba en "detectar"."""
        self.emit("language", track=track, lang=lang, nombre=LANG_NAMES.get(lang, lang))
        trad = self._trad
        if track == "mic" and trad is not None and self._trad_auto:
            trad.set_target(lang)

    def _on_translation(self, item: Any) -> None:
        turn = item.result.turn
        if self._trad_conn is not None and self._session_id is not None:
            update_translation(self._trad_conn, self._session_id, turn.track, turn.index, item.text)
        self.emit(
            "translation",
            session_id=self._session_id,
            track=turn.track,
            turn_index=turn.index,
            text=item.text,
            latency=item.latency,
        )

    def _aviso_permiso(self) -> None:
        """Lo más común que tarda al abrir el audio es una persona sin contestar."""
        self.emit(
            "status",
            message="el audio está tardando: revisa los permisos de captura de audio",
        )

    def _soltar(self, sources: list[Any]) -> None:
        """Suelta lo que se alcanzó a abrir, sin esperarlo: puede estar trabado igual."""
        for source in sources:
            threading.Thread(target=source.stop, name="audio-soltar", daemon=True).start()

    def start_capture(self, options: dict[str, Any]) -> dict[str, Any]:
        """Arranca la captura. Bloquea mientras carga los modelos: va en un hilo."""
        # El hilo que quedó trabado adentro de CoreAudio se llevó `_lock` puesto: sin
        # este atajo el segundo intento se colgaría esperándolo, otra vez sin decir nada.
        if self._audio_trabado:
            raise AudioTrabado(
                "El audio quedó trabado en el intento anterior y no se destraba solo.\n"
                "  Cerrá y volvé a abrir Nubara Talk."
            )
        try:
            return self._start_capture(options)
        except AudioTrabado:
            self._audio_trabado = True
            raise

    def _start_capture(self, options: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._running or self._stopping:
                raise RuntimeError("Ya hay una sesión corriendo o cerrándose.")

            mic = options.get("mic_device") or None
            # El audio del sistema sale del process tap nativo: se cuelga de la salida
            # que la Mac ya tiene puesta, sin crear ni cambiar ningún dispositivo. Pasar
            # otra cosa por `sys_device` sigue siendo posible, pero es el camino viejo.
            sys_device = options.get("sys_device") or TAP
            langs: dict[Track, str | None] = {
                "mic": options.get("lang_mic") or None,
                "sys": options.get("lang_sys") or None,
            }
            target = options.get("traducir") or None
            self._trad_auto = bool(target) and not langs["mic"]
            # Cuánto silencio para la reunión sola. La ventana manda lo que el usuario
            # eligió; 0 es "no parar nunca sola", y ahí el vigía sólo avisa.
            inactividad_s = plazo(options.get("inactividad_s"), INACTIVIDAD_S)

            self.emit("status", message="cargando el modelo de transcripción...")
            engine = TranscriptionEngine(
                self._on_result,
                backend=default_backend(),
                language_by_track=langs,
                on_language=self._on_language,
            )
            engine.warmup()

            if target:
                from src.translate.nllb import Translator
                from src.translate.worker import TranslationWorker

                self.emit("status", message="cargando el traductor...")
                if self._translator is None:
                    self._translator = Translator()
                self._trad_conn = connect(self._db_path)
                self._trad = TranslationWorker(self._translator, target, self._on_translation)
                self._trad.start()

            if mic is None:
                # El micrófono es el que el sistema ya tiene puesto. Si esa entrada es un
                # loopback (BlackHole y compañía), se saltea: no es el micrófono, es el
                # audio del sistema volviendo a entrar, y la pista `mic` grabaría doble.
                mic, aviso_mic = default_input_device()
                if aviso_mic:
                    self.emit("aviso", message=aviso_mic)

            # Sin Multi-Output activo, BlackHole no recibe nada y la pista `sys` queda
            # muda sin ningún error. Sólo aplica al camino viejo, elegido a mano.
            if sys_device != TAP:
                from src.audio.blackhole import check_default_output

                warning = check_default_output()
                if warning:
                    self.emit("aviso", message=warning)

            self.emit("status", message="abriendo el micrófono y el audio del sistema...")
            sources = [make_source("mic", mic), make_source("sys", sys_device)]
            try:
                for source in sources:
                    con_limite(
                        f"abrir la pista {source.track}", source.open, aviso=self._aviso_permiso
                    )
            except BaseException:
                # Cualquier fallo abriendo una pista deja a la otra ya reservada: sin
                # soltarla el micrófono se queda tomado hasta que muera el proceso.
                self._soltar(sources)
                raise

            session_id = uuid.uuid4().hex[:12]
            session_start = time.monotonic()
            # La sesión se guarda con reloj de pared para poder mostrarla como fecha;
            # los tiempos de cada segmento siguen siendo relativos a `session_start`.
            create_session(self._conn, session_id, time.time())
            self._writer = SessionWriter(self._conn, session_id)
            self._session_id = session_id

            engine.start()
            pipelines = [
                TrackPipeline(
                    source, TurnDetector(source.track, session_start), engine, session_start
                )
                for source in sources
            ]
            self.emit("status", message="arrancando la captura...")
            try:
                for source in sources:
                    con_limite(
                        f"arrancar la pista {source.track}",
                        source.start,
                        aviso=self._aviso_permiso,
                    )
            except BaseException:
                self._soltar(sources)
                # La fila de la sesión ya existe: sin cerrarla queda para siempre como
                # una reunión en curso que nunca grabó nada.
                end_session(self._conn, session_id, time.time())
                self._writer = None
                raise
            for pipe in pipelines:
                pipe.start()

            self._engine = engine
            self._sources = sources
            self._pipelines = pipelines
            self._running = True
            self._last_voice = time.monotonic()
            vigia = self._vigia_stop = threading.Event()

        self.emit("state", running=True, session_id=session_id, backend=engine.backend_name)
        # El micrófono abierto no se ve. El vigía es lo que lo hace visible: recuerda que
        # sigue escuchando y corta la reunión olvidada. Ver ADR-047.
        threading.Thread(
            target=self._vigilar,
            args=(session_id, vigia, inactividad_s),
            name="vigia-sesion",
            daemon=True,
        ).start()
        # El modelo se calienta mientras se habla: la primera respuesta de la reunión es
        # la que más se nota, y es justo la que pagaría la carga. Ver ADR-044.
        threading.Thread(target=self.warm_default, name="warm-llm", daemon=True).start()
        return {"session_id": session_id}

    def stop_capture(self) -> None:
        with self._lock:
            if self._stopping:
                return
            if not self._running:
                # Una ventana con la vista vieja pide parar algo que ya paró. Sin
                # contestarle se queda esperando para siempre un `state` que no llega.
                self.emit("state", running=False, session_id=self._session_id)
                return
            self._running = False
            self._stopping = True
            sources, self._sources = self._sources, []
            pipelines, self._pipelines = self._pipelines, []
            engine, self._engine = self._engine, None
            trad = self._trad
            trad_conn = self._trad_conn
            self._trad_auto = False
            session_id = self._session_id
            # Primero que nada: si el que para es el propio vigía, esto lo deja salir
            # del wait aunque abajo algo tarde.
            vigia, self._vigia_stop = self._vigia_stop, None
            if vigia is not None:
                vigia.set()

        # Soltar el audio es lo primero y va pase lo que pase: si algo de abajo falla, el
        # micrófono ya quedó libre y la próxima reunión puede arrancar.
        try:
            stoppers = [
                threading.Thread(target=source.stop, name="audio-parar") for source in sources
            ]
            for thread in stoppers:
                thread.start()
            for thread in stoppers:
                thread.join(timeout=5.0)
            for pipe in pipelines:
                pipe.join(timeout=5.0)

            if engine is not None:
                engine.stop(drain=True)
            if trad is not None:
                trad.stop()
            if trad_conn is not None:
                trad_conn.close()
            if session_id is not None:
                end_session(self._conn, session_id, time.time())
        finally:
            with self._lock:
                self._writer = self._trad = self._trad_conn = None
                self._stopping = False
                self.emit("state", running=False, session_id=session_id)

    def _vigilar(self, session_id: str, parar: threading.Event, inactividad_s: float) -> None:
        """Mira una sesión abierta y avisa —o la corta— cuando hace rato que nadie habla.

        Corre en su propio hilo por sesión y muere con ella: `parar` lo despierta apenas
        `stop_capture` empieza, así que no queda un vigía viejo mirando la sesión nueva.

        Dos avisos distintos, porque son dos olvidos distintos: la reunión que sigue y uno
        no se acuerda de que está grabando —`escuchando`, cada media hora—, y la reunión
        que ya terminó pero quedó abierta —`inactividad`, por silencio—. El corte solo es
        lo único que toca el estado; todo lo demás es decirlo. Ver ADR-047.
        """
        abierta = time.monotonic()
        proximo_aviso = abierta + RECORDATORIO_S
        # A mitad de camino del corte se avisa: da tiempo a seguir hablando o a parar a
        # mano antes de que la app decida sola.
        aviso_s = inactividad_s / 2 if inactividad_s else 0.0
        callada = False

        while not parar.wait(VIGILANCIA_S):
            # La sesión pudo haber parado y arrancado otra mientras se dormía.
            if not self._running or self._session_id != session_id:
                return

            ahora = time.monotonic()
            silencio = ahora - self._last_voice

            if inactividad_s and silencio >= inactividad_s:
                self.emit(
                    "inactividad",
                    session_id=session_id,
                    estado="parando",
                    silencio_s=silencio,
                    limite_s=inactividad_s,
                )
                # Sin candado puesto: `stop_capture` toma `_lock` por su cuenta.
                self.stop_capture()
                return

            en_silencio = bool(aviso_s) and silencio >= aviso_s
            if en_silencio != callada:
                callada = en_silencio
                self.emit(
                    "inactividad",
                    session_id=session_id,
                    estado="aviso" if en_silencio else "activa",
                    silencio_s=silencio,
                    limite_s=inactividad_s,
                    restante_s=max(0.0, inactividad_s - silencio),
                )

            # Mientras está avisando por silencio, el recordatorio sobra: sería el mismo
            # aviso dos veces.
            if ahora >= proximo_aviso and not en_silencio:
                proximo_aviso = ahora + RECORDATORIO_S
                self.emit("escuchando", session_id=session_id, abierta_s=ahora - abierta)

    # ------------------------------------------------------------------ consultas

    def answers(self, session_id: str) -> list[dict[str, Any]]:
        return [_row(r) for r in answers_for_session(self._conn, session_id)]

    def sessions(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT s.id, s.started_at, s.ended_at, s.title, COUNT(g.id) AS segmentos
            FROM sessions s LEFT JOIN segments g ON g.session_id = s.id
            GROUP BY s.id ORDER BY s.started_at DESC LIMIT 50
            """
        )
        return [_row(r) for r in rows]

    def transcript(self, session_id: str) -> list[dict[str, Any]]:
        return [_row(r) for r in transcript(self._conn, session_id)]

    def search(self, query: str, session_id: str | None) -> list[dict[str, Any]]:
        try:
            return [_row(r) for r in search(self._conn, query, session_id=session_id)]
        except sqlite3.OperationalError as exc:
            # FTS5 tiene su propia sintaxis: un `"` suelto es un error, no cero
            # resultados. Se lo devolvemos al usuario en vez de tragarlo.
            raise RuntimeError(f"Consulta inválida para FTS5: {exc}") from exc

    def prompt_catalog(self) -> dict[str, Any]:
        return {
            "templates": [
                {
                    "id": t.id,
                    "nombre": t.nombre,
                    "corto": t.corto,
                    "descripcion": t.descripcion,
                    "idioma": t.idioma,
                    # Las que amplían algo ya contestado no se ofrecen sueltas: la
                    # ventana las pone como botón sobre cada respuesta.
                    "usa_respuesta": t.usa_respuesta,
                    # Las que piden un texto escrito a mano viven en la barra de la
                    # reunión, no en un botón: sin la pregunta no hay nada que mandar.
                    "usa_pregunta": t.usa_pregunta,
                    "ampliar_con": t.ampliar_con,
                    # Con qué se etiqueta la respuesta en el panel: es lo que distingue
                    # una ampliación de una traducción sin leerlas.
                    "etiqueta": t.etiqueta,
                    # Pasos internos de otra plantilla: no se ofrecen en el menú.
                    "oculto": t.oculto,
                    # Las de sesión corren sobre la reunión entera: la ventana las
                    # dispara desde el botón de resumen, no desde cada frase.
                    "alcance": t.alcance,
                }
                for t in self._prompts.prompts.values()
            ],
            "clis": [
                {
                    "id": c.id,
                    "nombre": c.etiqueta,
                    "tipo": c.tipo,
                    "command": c.binario or c.modelo,
                    "local": c.local,
                    # El estado sale del recuerdo de hace un rato: este catálogo se pinta
                    # en cada conexión y sondear tres servidores ahí demora la ventana.
                    # El panel de modelos lo pide fresco.
                    "installed": providers.ready(c, max_age=30.0),
                }
                for c in self._prompts.candidates
            ],
        }

    # ------------------------------------------------------------------ modelos

    def _spec(self, model_id: str) -> Any:
        for spec in self._prompts.candidates:
            if spec.id == model_id:
                return spec
        raise RuntimeError(f"No hay ningún modelo con id {model_id!r}.")

    def model_catalog(self, fresh: bool = True) -> dict[str, Any]:
        """Todo lo que necesita el panel de modelos: qué hay, cómo está y qué se puede agregar.

        El valor de una clave no sale nunca de acá: se dice si está y de dónde salió, y
        nada más. Ver ADR-044.
        """
        salida = []
        for spec in self._prompts.candidates:
            estado = providers.status(spec, max_age=0.0 if fresh else 30.0)
            salida.append(
                {
                    **models.dump(spec),
                    # `nombre` va como está, vacío incluido: si se lo completara con el
                    # id, guardar desde la ventana lo dejaría escrito para siempre.
                    "estado": estado.estado,
                    "detalle": estado.detalle,
                    "accion": estado.accion,
                    "cargado": estado.cargado,
                    "necesita_clave": spec.necesita_clave,
                    "tiene_clave": keys.has(spec.id, spec.api_key_env),
                    "clave_desde": keys.source(spec.id, spec.api_key_env),
                }
            )
        return {
            "modelos": salida,
            "presets": models.PRESETS,
            "tipos": list(models.TIPOS),
            "timeout_s": self._prompts.timeout_s,
            "archivo": str(self._prompts.catalog_path),
        }

    def save_models(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Guarda el catálogo y lo recarga. Falla antes de escribir si algo no cierra."""
        specs = models.parse_all(payload.get("modelos") or [])
        if not specs:
            raise RuntimeError("Dejá al menos un modelo: sin ninguno no hay quién conteste.")
        timeout_s = float(payload.get("timeout_s") or self._prompts.timeout_s)
        models.save_catalog(specs, timeout_s, self._prompts.catalog_path)
        providers.olvidar_estado()
        self._prompts = load_prompts(self._config_path) if self._config_path else load_prompts()
        return self.model_catalog()

    def set_model_key(self, model_id: str, valor: str) -> None:
        """Guarda la clave de un modelo fuera del repo, con permisos 0600."""
        self._spec(model_id)
        keys.set_key(model_id, valor)
        providers.olvidar_estado(model_id)

    def test_model(self, model_id: str) -> dict[str, Any]:
        """Le pide una palabra al modelo y mide cuánto tardó. Es el botón "Probar"."""
        spec = self._spec(model_id)
        t0 = time.perf_counter()
        salida = bridge.LlmCli(spec, timeout_s=min(self._prompts.timeout_s, 60.0)).run(
            "Contestá solamente con la palabra: listo"
        )
        return {
            "id": model_id,
            "ok": True,
            "texto": salida.text.strip()[:200],
            "elapsed": round(time.perf_counter() - t0, 2),
        }

    def available_models(self, model_id: str) -> dict[str, Any]:
        """Qué modelos ofrece ese servidor: los bajados en ollama, el /models de OpenAI.

        Es lo que evita tener que acordarse del nombre exacto y escribirlo bien a la
        primera para enterarse recién al mandar el primer fragmento.
        """
        spec = self._spec(model_id)
        if spec.tipo == "ollama":
            nombres = sorted(m.get("name", "") for m in providers.ollama_tags(spec.base, timeout=10.0))
        elif spec.tipo == "openai":
            nombres = providers.openai_models(spec, timeout=10.0)
        else:
            nombres = []
        return {"id": model_id, "modelos": [n for n in nombres if n]}

    def pull_model(self, model_id: str, modelo: str = "") -> dict[str, Any]:
        """Baja un modelo de ollama informando el avance, sin ir a la terminal."""
        spec = self._spec(model_id)
        if spec.tipo != "ollama":
            raise RuntimeError(f"{spec.etiqueta}: sólo se pueden bajar modelos de ollama desde acá.")
        nombre = modelo or spec.modelo

        def progreso(evento: dict[str, Any]) -> None:
            total, hecho = evento.get("total") or 0, evento.get("completed") or 0
            self.emit(
                "modelo_progreso",
                id=model_id,
                modelo=nombre,
                estado=evento.get("status", ""),
                pct=round(100 * hecho / total, 1) if total else None,
            )

        providers.ollama_pull(spec.base, nombre, progreso)
        providers.olvidar_estado(model_id)
        self.emit("modelo_progreso", id=model_id, modelo=nombre, estado="listo", pct=100.0)
        return self.model_catalog()

    def preload_model(self, model_id: str = "") -> dict[str, Any]:
        """Deja el modelo caliente en memoria: la primera respuesta deja de pagar la carga."""
        spec = self._spec(model_id) if model_id else bridge.pick(self._prompts.candidates)
        if spec.tipo != "ollama":
            return {"id": spec.id, "cargado": False}
        providers.ollama_precargar(spec.base, spec.modelo, spec.opciones.get("keep_alive", "30m"))
        providers.olvidar_estado(spec.id)
        return {"id": spec.id, "cargado": True}

    def warm_default(self) -> None:
        """Precarga el modelo de siempre al arrancar una reunión, sin molestar si falla."""
        try:
            spec = bridge.pick(self._prompts.candidates)
        except bridge.LlmError as exc:
            # Que no haya modelo no puede impedir grabar: la transcripción no lo usa.
            self.emit("aviso", message=str(exc).splitlines()[0])
            return
        if spec.tipo != "ollama":
            return
        try:
            providers.ollama_precargar(spec.base, spec.modelo, spec.opciones.get("keep_alive", "30m"))
        except Exception:  # noqa: BLE001 — es una optimización, no un paso del arranque
            log.debug("no se pudo precargar %s", spec.id, exc_info=True)

    def _pick_cli(self, *wanted: str | None) -> Any:
        """Elige con qué CLI correr.

        Preferencia explícita de la ventana, si no la de la plantilla, si no la primera
        instalada. Una preferencia que no está instalada no puede romper la llamada: se
        cae al orden de siempre.
        """
        for name in wanted:
            if not name:
                continue
            try:
                candidate = bridge.pick(self._prompts.candidates, name)
            except bridge.LlmError:
                continue
            if bridge.available(candidate):
                return candidate
        return bridge.pick(self._prompts.candidates)

    def _pick_vision(self, *wanted: str | None) -> Any:
        """Como `_pick_cli`, pero sólo entre los modelos locales que ven. Ver ADR-055."""
        for name in wanted:
            spec = next((c for c in self._prompts.candidates if c.id == name), None)
            if spec and bridge.available(spec) and providers.ve_imagenes(spec):
                return spec
        for spec in self._prompts.candidates:
            if bridge.available(spec) and providers.ve_imagenes(spec):
                return spec
        raise providers.NoModelReady(SIN_MODELO_QUE_VE)

    def ask(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Arma el prompt con los segmentos elegidos y lo manda a la CLI."""
        template = self._prompts.prompts.get(payload.get("template", ""))
        if template is None:
            raise RuntimeError(f"No existe la plantilla {payload.get('template')!r}.")

        session_id = payload.get("session_id") or self._session_id
        pregunta = (payload.get("pregunta") or "").strip()
        if template.usa_pregunta and not pregunta:
            raise RuntimeError("Escribí la pregunta antes de mandarla.")

        pantalla = template.usa_pantalla
        if pantalla:
            # Un visor ve la pantalla sólo si el anfitrión la comparte. Pedirle al modelo
            # que la describa sería verla por otro camino, sin que el anfitrión lo sepa.
            # `remoto` lo pone `atender` según de dónde vino el pedido, no la ventana.
            if payload.get("remoto") and not self.screen_sharing:
                raise RuntimeError(PANTALLA_NO_COMPARTIDA)
            pregunta = pregunta or PREGUNTA_PANTALLA

        keys = payload.get("keys") or []
        rows: list[sqlite3.Row] = []
        for key in keys:
            row = self._conn.execute(
                "SELECT * FROM segments WHERE session_id = ? AND track = ? AND turn_index = ?",
                (session_id, key["track"], key["turn_index"]),
            ).fetchone()
            if row is not None:
                rows.append(row)

        if rows:
            rows.sort(key=lambda r: r["t_start"])
            fragmento = "\n".join(
                f"{SPEAKER.get(r['track'], r['track'])}: {r['text']}" for r in rows
            )
            first = rows[0]["t_start"]
            contexto_rows = self._conn.execute(
                "SELECT * FROM segments WHERE session_id = ? AND t_start < ?"
                " ORDER BY t_start DESC LIMIT ?",
                (session_id, first, int(payload.get("contexto", 4))),
            ).fetchall()
            contexto = "\n".join(
                f"{SPEAKER.get(r['track'], r['track'])}: {r['text']}"
                for r in reversed(contexto_rows)
            )
        elif keys:
            raise RuntimeError("Los fragmentos elegidos no están en la base todavía.")
        elif pantalla:
            # Con la pantalla alcanza con lo último que se dijo: es lo que le da sentido a
            # lo que se está mirando. La reunión puede no haber empezado todavía.
            lines, keys = self.session_lines(session_id) if session_id else ([], [])
            lines, keys = lines[-PANTALLA_RENGLONES:], keys[-PANTALLA_RENGLONES:]
            fragmento = "\n".join(lines) or "(todavía no se dijo nada)"
            contexto = ""
        elif template.usa_pregunta:
            # Preguntar sin elegir nada es preguntar sobre la reunión: es lo que uno
            # espera de una barra que dice "preguntá lo que quieras". Si la reunión no
            # entra en una pasada se manda el último tramo, que es sobre lo que casi
            # siempre se pregunta; para el todo está el resumen, que sí trabaja por
            # tramos.
            lines, keys = self.session_lines(session_id)
            if not lines:
                raise RuntimeError("Esa reunión no tiene nada transcrito todavía.")
            fragmento = chunk_lines(lines)[-1]
            # Los turnos que se guardan son los del tramo que se mandó y no los de la
            # reunión entera: son los que va a volver a usar quien amplíe esta
            # respuesta, y ahí sí el prompt se arma con cada turno.
            keys = keys[-len(fragmento.splitlines()) :]
            contexto = ""
        else:
            raise RuntimeError("No hay ningún fragmento seleccionado.")

        if pantalla:
            spec = self._pick_vision(payload.get("cli"), template.cli)
            # Antes de `answer_start`: si no hay permiso, el error llega sin tarjeta
            # colgada en ninguna ventana.
            images: tuple[bytes, ...] = (self._still(),)
        else:
            spec = self._pick_cli(payload.get("cli"), template.cli)
            images = ()
        # Sin frases elegidas (la pantalla), el idioma de la reunión sale de lo último que
        # se dijo: es lo que se está hablando mientras se mira la pantalla.
        lang_rows = rows
        if not lang_rows and pantalla and session_id:
            lang_rows = self._conn.execute(
                "SELECT lang FROM segments WHERE session_id = ? ORDER BY t_start DESC LIMIT ?",
                (session_id, PANTALLA_RENGLONES),
            ).fetchall()
        idioma = answer_language(
            lang_rows, payload.get("idioma"), template.idioma, payload.get("propio") or "español"
        )
        prompt = template.render(
            fragmento=fragmento,
            contexto=contexto,
            idioma=idioma,
            respuesta=payload.get("respuesta", ""),
            instrucciones=format_instructions(payload.get("instrucciones")),
            pregunta=pregunta,
        )
        cli = bridge.LlmCli(spec, timeout_s=self._prompts.timeout_s)
        # Los trozos salen por el canal de broadcast a medida que el modelo escribe: la
        # respuesta completa tarda lo mismo, pero se empieza a leer varios segundos antes.
        # Cada mensaje del stream dice de qué reunión es: si mientras se escribe se
        # arranca otra, la ventana descarta lo que ya no le corresponde en vez de
        # pintarlo dentro de la reunión nueva.
        self.emit(
            "answer_start",
            session_id=session_id,
            template=template.id,
            cli=spec.id,
            local=spec.local,
            idioma=idioma,
            fragmento=fragmento,
            parent_id=payload.get("parent_id"),
            pregunta=pregunta,
            # El `req` es el del pedido de la ventana: con varios en fila, es como sabe
            # en qué tarjeta va lo que llega.
            req=payload.get("req"),
        )
        response = cli.run(
            prompt,
            on_chunk=lambda piece: self.emit("answer_chunk", session_id=session_id, text=piece),
            images=images,
        )

        created_at = time.time()
        answer_id = save_answer(
            self._conn,
            session_id=session_id,
            created_at=created_at,
            template=template.id,
            cli=response.cli_id,
            local=spec.local,
            lang=idioma,
            fragmento=fragmento,
            turnos=json.dumps(keys),
            text=response.text,
            parent_id=payload.get("parent_id"),
            pregunta=pregunta,
        )
        return {
            "session_id": session_id,
            "id": answer_id,
            "created_at": created_at,
            "template": template.id,
            "fragmento": fragmento,
            # Los turnos vuelven con la respuesta: son los que necesita la ventana
            # para poder pedir una ampliación de esta misma respuesta.
            "turnos": json.dumps(keys),
            "parent_id": payload.get("parent_id"),
            "pregunta": pregunta,
            "req": payload.get("req"),
            "text": response.text,
            "idioma": idioma,
            "cli": response.cli_id,
            "local": spec.local,
            "elapsed": response.elapsed,
        }


    # ------------------------------------------------------------------ resumen

    def _still(self) -> bytes:
        """La captura para el modelo. Si macOS no da ninguna pantalla en ese momento
        (pasa mientras reconfigura las pantallas) y se está compartiendo, sirve el
        último cuadro de la transmisión: es la misma pantalla, con menos resolución."""
        try:
            return grab_still(source=self._screen_source)
        except SourceGone:
            raise  # lo elegido se cerró: un cuadro viejo sería contestar sobre otra cosa
        except Exception:
            frame = self._screen_frame
            if frame is None:
                raise
            log.warning("captura fallida; uso el último cuadro compartido", exc_info=True)
            return frame

    def session_lines(self, session_id: str) -> tuple[list[str], list[dict[str, Any]]]:
        """La conversación entera como renglones `Quién: texto`, sin ecos ni parciales."""
        rows = [r for r in transcript(self._conn, session_id) if (r["text"] or "").strip()]
        # Los parciales son texto que todavía podía cambiar; si hay confirmados, sobran.
        confirmed = [r for r in rows if r["status"] == "confirmed"]
        kept = dedup_turns(confirmed or rows)
        lines = [f"{SPEAKER.get(r['track'], r['track'])}: {r['text'].strip()}" for r in kept]
        keys = [{"track": r["track"], "turn_index": r["turn_index"]} for r in kept]
        return lines, keys

    def name_session(self, session_id: str, resumen: str, idioma: str) -> str:
        """Le pone nombre a la sesión a partir del resumen recién escrito.

        Sale del resumen y no de la transcripción: el resumen ya decantó de qué se
        trató, así que el título sale de un prompt corto y barato en vez de otra pasada
        sobre la reunión entera.
        """
        template = self._prompts.prompts.get("titulo_reunion")
        if template is None:
            return ""
        spec = self._pick_cli(template.cli)
        try:
            salida = bridge.LlmCli(spec, timeout_s=self._prompts.timeout_s).run(
                template.render(fragmento=resumen[:MAX_CHARS_TRAMO], idioma=idioma)
            )
        except Exception:  # noqa: BLE001 — el resumen ya está guardado; el título es de más
            log.exception("no se pudo nombrar la sesión %s", session_id)
            return ""
        titulo = clean_title(salida.text)
        if titulo:
            set_session_title(self._conn, session_id, titulo)
        return titulo

    def summarize(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Resume la reunión entera.

        Si la transcripción no entra en una sola pasada se resume por tramos y después
        se resume el conjunto. Es más lento y pierde algún detalle, pero es preferible a
        mandar un prompt que el modelo va a truncar por el medio sin avisar.
        """
        session_id = payload.get("session_id") or self._session_id
        if not session_id:
            raise RuntimeError("No hay ninguna reunión abierta para resumir.")

        final = self._prompts.prompts.get("resumen_reunion")
        if final is None:
            raise RuntimeError("Falta la plantilla 'resumen_reunion' en config/prompts.yaml.")

        lines, keys = self.session_lines(session_id)
        if not lines:
            raise RuntimeError("Esa reunión no tiene nada transcrito todavía.")

        propio = payload.get("propio") or "español"
        asked = payload.get("idioma")
        idioma = asked if asked and asked != "auto" else propio
        instrucciones = format_instructions(payload.get("instrucciones"))
        started = time.perf_counter()

        # Un resumen se pide una vez, al final, y sobre un texto mucho más largo que una
        # respuesta: el tiempo de espera de siempre se queda corto.
        timeout_s = max(self._prompts.timeout_s, 300.0)

        chunks = chunk_lines(lines)
        if len(chunks) > 1:
            parte = self._prompts.prompts.get("resumen_parte")
            if parte is None:
                raise RuntimeError("Falta la plantilla 'resumen_parte' en config/prompts.yaml.")
            spec_parte = self._pick_cli(parte.cli)
            notas = []
            for i, chunk in enumerate(chunks, 1):
                self.emit(
                    "status",
                    session_id=session_id,
                    message=f"resumiendo tramo {i} de {len(chunks)}…",
                )
                salida = bridge.LlmCli(spec_parte, timeout_s=timeout_s).run(
                    parte.render(fragmento=chunk, idioma=idioma)
                )
                notas.append(f"--- tramo {i} de {len(chunks)} ---\n{salida.text.strip()}")
            material = "\n\n".join(notas)
        else:
            material = chunks[0]

        spec = self._pick_cli(payload.get("cli"), final.cli)
        etiqueta = f"Reunión entera · {len(keys)} turnos"
        if len(chunks) > 1:
            etiqueta += f" · {len(chunks)} tramos"

        self.emit("status", session_id=session_id, message="armando el resumen…")
        self.emit(
            "answer_start",
            session_id=session_id,
            template=final.id,
            cli=spec.id,
            local=spec.local,
            idioma=idioma,
            fragmento=etiqueta,
            parent_id=None,
            req=payload.get("req"),
        )
        response = bridge.LlmCli(spec, timeout_s=timeout_s).run(
            final.render(fragmento=material, idioma=idioma, instrucciones=instrucciones),
            on_chunk=lambda piece: self.emit("answer_chunk", session_id=session_id, text=piece),
        )

        created_at = time.time()
        # Se guarda como una respuesta más: así vuelve sola al reabrir la sesión, sin
        # una tabla ni un panel aparte. En `fragmento` va la etiqueta y no la
        # transcripción: el texto completo ya está en `segments`, y los turnos exactos
        # quedan en `turnos`.
        answer_id = save_answer(
            self._conn,
            session_id=session_id,
            created_at=created_at,
            template=final.id,
            cli=response.cli_id,
            local=spec.local,
            lang=idioma,
            fragmento=etiqueta,
            turnos=json.dumps(keys),
            text=response.text,
            parent_id=None,
        )
        # El título va después de guardar: si falla, el resumen ya está a salvo.
        self.emit("status", session_id=session_id, message="nombrando la reunión…")
        titulo = self.name_session(session_id, response.text, idioma)
        self.emit("sessions", rows=self.sessions())
        self.emit("status", session_id=session_id, message="resumen listo")
        return {
            "session_id": session_id,
            "titulo": titulo,
            "id": answer_id,
            "created_at": created_at,
            "template": final.id,
            "fragmento": etiqueta,
            "turnos": json.dumps(keys),
            "parent_id": None,
            "req": payload.get("req"),
            "text": response.text,
            "idioma": idioma,
            "cli": response.cli_id,
            "local": spec.local,
            "elapsed": time.perf_counter() - started,
            "tramos": len(chunks),
            "turnos_usados": len(keys),
        }



# ---------------------------------------------------------------------- protocolo


class Client:
    """Una ventana conectada.

    Existe por el candado: los mensajes se atienden en paralelo y el broadcast corre por
    su lado, así que dos corrutinas pueden querer escribir en el mismo socket a la vez.
    """

    def __init__(self, socket: ServerConnection, remote: bool) -> None:
        self.socket = socket
        self.remote = remote
        self._lock = asyncio.Lock()
        self.events: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        # La pantalla no hace cola: si el visor va lento, el frame viejo se pisa con el
        # nuevo. Una cola de JPEG crecería sin techo o cortaría al visor por lento.
        self._frame: bytes | None = None
        self._frame_ready = asyncio.Event()

    async def relay_events(self) -> None:
        while True:
            await self.send(await self.events.get())

    def offer_frame(self, jpeg: bytes) -> None:
        self._frame = jpeg
        self._frame_ready.set()

    async def relay_frames(self) -> None:
        while True:
            await self._frame_ready.wait()
            self._frame_ready.clear()
            frame, self._frame = self._frame, None
            if frame is not None:
                await self.send(frame)

    async def send(self, message: str | bytes) -> None:
        async with self._lock:
            await self.socket.send(message)


# Lo que se atiende al toque, sin hacer fila detrás de un pedido pesado. Son los
# controles y las lecturas de la base: parar la captura no puede esperar a que termine
# un resumen de varios minutos.
LIVIANOS = {"start", "stop", "sessions", "transcript", "answers", "search", "screen_share",
            "screen_sources", "screen_source"}

# Pedidos al LLM que un visor puede tener en fila a la vez. Alcanza de sobra para una
# persona; más es un visor roto o abusivo llenando la fila del anfitrión.
MAX_REMOTE_PENDING = 8


async def handle(hub: Hub, socket: ServerConnection, token: str | None = None) -> None:
    remote = token is not None
    if remote:
        try:
            attempt = await asyncio.wait_for(socket.recv(), 5)
        except (TimeoutError, websockets.exceptions.ConnectionClosed):
            return
        if not isinstance(attempt, str) or not hmac.compare_digest(attempt.encode(), token.encode()):
            await socket.close(1008, "Enlace LAN inválido")
            return
        await socket.send("paired")

    client = Client(socket, remote)
    tasks: set[asyncio.Task[None]] = set()
    relay = None
    frames = None
    try:
        # El visor también recibe las plantillas: con ellas arma los botones para pedirle
        # respuestas al anfitrión.
        catalogo = await asyncio.to_thread(hub.prompt_catalog)
        await client.send(json.dumps({"type": "prompts", **catalogo}))
        if not remote and hub.lan_error:
            await client.send(json.dumps({"type": "error", "message": hub.lan_error, "code": "lan"}))
        hub._clients.add(client)
        engine = hub._engine
        await client.send(json.dumps({
            "type": "state", "snapshot": True, "running": hub._running or hub._stopping,
            "session_id": hub._session_id, "backend": engine.backend_name if engine else "",
            "screen": hub.screen_sharing, "lan_host": hub.lan_host,
            # Sólo a la ventana local: puede ser el título de una ventana.
            **({} if remote else {"source": hub.screen_source()}),
        }))
        relay = asyncio.create_task(client.relay_events())
        if remote:
            frames = asyncio.create_task(client.relay_frames())
            if hub._screen_frame is not None:
                client.offer_frame(hub._screen_frame)

        async for raw in socket:
            if remote:
                try:
                    message = json.loads(raw)
                except (ValueError, UnicodeError):
                    await socket.close(1008, "Mensaje inválido")
                    break
                kind = message.get("type") if isinstance(message, dict) else None
                if kind not in VIEWER_REQUESTS:
                    await socket.close(1008, "El visor LAN sólo puede leer y pedir respuestas")
                    break
                if kind not in REMOTE_ACTIONS:
                    await atender(hub, client, raw)
                    continue
                # Una respuesta tarda: si se atendiera acá, el visor no podría ni buscar
                # mientras el LLM escribe.
                if len(tasks) >= MAX_REMOTE_PENDING:
                    await client.send(json.dumps({
                        "type": "error", "req": message.get("req"),
                        "message": "El anfitrión ya tiene demasiados pedidos de este visor en fila.",
                    }))
                    continue
            task = asyncio.create_task(atender(hub, client, raw))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    finally:
        hub._clients.discard(client)
        pending = [*tasks, *(t for t in (relay, frames) if t)]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


async def atender(hub: Hub, client: Client, raw: Any) -> None:
    """Atiende un mensaje. Los errores vuelven por el mismo socket, nunca matan la tarea."""
    req = kind = None
    try:
        message = json.loads(raw)
        req, kind = message.get("req"), message.get("type")
        # De dónde vino lo dice el socket, nunca el mensaje: un visor no puede hacerse
        # pasar por la ventana del anfitrión.
        message["remoto"] = client.remote
        await dispatch(hub, client, message)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — cualquier fallo vuelve como error
        log.exception("fallo atendiendo %s", raw[:120])
        # Las otras ventanas ya pusieron la tarjeta con `answer_start`: sin esto
        # quedaría "escribiendo…" para siempre. El error en sí va sólo a quien pidió.
        if kind in REMOTE_ACTIONS and req:
            hub.emit("answer_failed", req=req)
        # `code` es lo que deja a la ventana ofrecer la salida en vez de sólo
        # avisar: sin modelo listo, abre el panel de modelos. Ver ADR-044.
        with contextlib.suppress(websockets.exceptions.ConnectionClosed):
            await client.send(
                json.dumps(
                    {
                        "type": "error",
                        "message": str(exc),
                        "code": getattr(exc, "code", ""),
                        # Con qué pedido falló: la ventana saca su tarjeta y no otra.
                        "req": req,
                    }
                )
            )


async def dispatch(hub: Hub, socket: Client, message: dict[str, Any]) -> None:
    kind = message.get("type")

    # El LLM, la base y los modelos siguen atendiendo de a uno: lo que cambia es que la
    # fila ya no arrastra a los controles de la captura.
    if kind not in LIVIANOS and hub._work is not None:
        async with hub._work:
            return await dispatch_lento(hub, socket, message)

    if kind == "screen_share":
        # Sólo llega de la ventana local: el visor no puede pedirlo (VIEWER_REQUESTS).
        await asyncio.to_thread(hub.set_screen_share, bool(message.get("on")))
        return
    if kind == "screen_sources":
        try:
            found = await asyncio.to_thread(hub.screen_sources)
        except Exception as exc:  # noqa: BLE001 — el motivo se lee en el selector
            log.warning("no se pudieron listar las pantallas", exc_info=True)
            found = {"rows": [], "error": str(exc)}
        await socket.send(json.dumps({"type": "screen_sources", **found}))
        return
    if kind == "screen_source":
        await asyncio.to_thread(hub.set_screen_source, str(message.get("id", "")))
        return

    if kind == "start":
        # Cargar modelos bloquea varios segundos: fuera del loop, o la UI se congela.
        await asyncio.to_thread(hub.start_capture, message)
    elif kind == "stop":
        await asyncio.to_thread(hub.stop_capture)
    elif kind == "sessions":
        await socket.send(json.dumps({"type": "sessions", "rows": hub.sessions()}))
    elif kind == "transcript":
        session_id = message["session_id"]
        rows = hub.transcript(session_id)
        await socket.send(
            json.dumps({"type": "transcript", "session_id": session_id, "rows": rows})
        )
        # Las respuestas viajan con la transcripción: abrir una sesión vieja tiene que
        # traer también lo que el LLM había contestado en su momento.
        await socket.send(
            json.dumps(
                {"type": "answers", "session_id": session_id, "rows": hub.answers(session_id)}
            )
        )
    elif kind == "answers":
        session_id = message.get("session_id") or hub._session_id
        rows = hub.answers(session_id) if session_id else []
        await socket.send(json.dumps({"type": "answers", "session_id": session_id, "rows": rows}))
    elif kind == "search":
        rows = hub.search(message.get("q", ""), message.get("session_id"))
        await socket.send(json.dumps({"type": "search_result", "rows": rows}))
    else:
        raise RuntimeError(f"Mensaje desconocido: {kind!r}")


async def dispatch_lento(hub: Hub, socket: Client, message: dict[str, Any]) -> None:
    """Lo que ocupa el LLM o la red. Corre con el candado de `hub._work` puesto."""
    kind = message.get("type")

    # La respuesta terminada va a todas las ventanas, como su comienzo y sus trozos: la
    # pida el anfitrión o un visor, se ve en las dos. Quién la pidió lo dice el `req`.
    if kind == "ask":
        answer = await asyncio.to_thread(hub.ask, message)
        hub.emit("answer", **answer)
        hub.emit("answer_saved", session_id=answer["session_id"])
    elif kind == "resumen":
        answer = await asyncio.to_thread(hub.summarize, message)
        hub.emit("answer", **answer)
        hub.emit("answer_saved", session_id=answer["session_id"])

    # ---------------------------------------------------------------- modelos
    elif kind == "modelos":
        catalogo = await asyncio.to_thread(hub.model_catalog, bool(message.get("fresco", True)))
        await socket.send(json.dumps({"type": "modelos", **catalogo}))
    elif kind == "modelos_guardar":
        catalogo = await asyncio.to_thread(hub.save_models, message)
        await socket.send(json.dumps({"type": "modelos", **catalogo}))
        # El desplegable de la barra muestra los mismos modelos: si cambió el catálogo,
        # lo que hay en pantalla quedó viejo para todos los clientes.
        hub.emit("prompts", **await asyncio.to_thread(hub.prompt_catalog))
    elif kind == "modelo_clave":
        await asyncio.to_thread(hub.set_model_key, message["id"], message.get("valor", ""))
        catalogo = await asyncio.to_thread(hub.model_catalog)
        await socket.send(json.dumps({"type": "modelos", **catalogo}))
    elif kind == "modelo_probar":
        try:
            resultado = await asyncio.to_thread(hub.test_model, message["id"])
        except Exception as exc:  # noqa: BLE001 — probar es justamente para ver qué falla
            resultado = {"id": message["id"], "ok": False, "error": str(exc)}
        await socket.send(json.dumps({"type": "modelo_prueba", **resultado}))
    elif kind == "modelos_disponibles":
        try:
            resultado = await asyncio.to_thread(hub.available_models, message["id"])
        except Exception as exc:  # noqa: BLE001 — sin lista se escribe el nombre a mano
            resultado = {"id": message["id"], "modelos": [], "error": str(exc)}
        await socket.send(json.dumps({"type": "modelos_disponibles", **resultado}))
    elif kind == "modelo_bajar":
        catalogo = await asyncio.to_thread(
            hub.pull_model, message["id"], message.get("modelo", "")
        )
        await socket.send(json.dumps({"type": "modelos", **catalogo}))
    elif kind == "modelo_precargar":
        resultado = await asyncio.to_thread(hub.preload_model, message.get("id", ""))
        await socket.send(json.dumps({"type": "modelo_cargado", **resultado}))
    else:
        raise RuntimeError(f"Mensaje desconocido: {kind!r}")


async def main_async(db: Path, config: Path | None, port: int, supervised: bool = False) -> None:
    stop = asyncio.Event()
    watch_parent(stop, supervised)
    viewer = LAN_DIR / "viewer.json"
    host = LAN_DIR / "pair.json"

    async with contextlib.AsyncExitStack() as stack:
        if viewer.exists():
            # Un viewer.json roto no tumba el sidecar: la ventana queda en modo visor y
            # muestra por qué no puede conectarse.
            await serve_window(port, stop, LAN_DIR)
            return

        hub = Hub(db, config)
        hub.bind(asyncio.get_running_loop())
        await stack.enter_async_context(serve(lambda s: handle(hub, s), HOST, port, origins=LOCAL_ORIGINS))
        if host.exists():
            try:
                pairing = load_pairing(host)
                await stack.enter_async_context(serve(
                    lambda s: handle(hub, s, pairing["token"]),
                    pairing["host"], pairing["port"], max_size=64 * 1024, **host_options(LAN_DIR),
                ))
                hub.lan_host = True
                log.info("Compartiendo reuniones en %s", pairing["url"])
            except (OSError, ValueError, ssl.SSLError) as exc:
                # Lo típico es que la IP del archivo ya no sea de esta máquina (DHCP).
                # Queda en el log y además se le avisa a cada ventana que se conecte.
                hub.lan_error = f"No se pudo compartir por LAN: {exc}"
                log.error("%s", hub.lan_error)

        pump = asyncio.create_task(hub.pump())
        try:
            await stop.wait()
        finally:
            await asyncio.to_thread(hub.set_screen_share, False)
            await asyncio.to_thread(hub.stop_capture)
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)


def main() -> int:
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Sidecar de la UI de nubara-talk")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--supervised", action="store_true")
    args = parser.parse_args()

    try:
        asyncio.run(main_async(args.db, args.config, args.port, args.supervised))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
