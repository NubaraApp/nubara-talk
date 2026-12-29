"""Tests de integración del enlace LAN.

Levantan sockets reales en 127.0.0.1 con el código de producción: el anfitrión con
`handle()` detrás de TLS, el visor con `serve_viewer()` y `main_async()` completo para
los casos de arranque. No capturan audio ni llaman al LLM.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import ssl
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from src.screen.capture import MAC_DENIED
from src.store.db import create_session, upsert_segment
from src.ui import lan
from src.ui.server import Hub, handle, main_async

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("needs_openssl")]

TIMEOUT = 5


# ------------------------------------------------------------------ helpers


def run(coro) -> Any:
    return asyncio.run(asyncio.wait_for(coro, 30))


async def recv(ws, timeout: float = TIMEOUT) -> dict:
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def recv_type(ws, kind: str, timeout: float = TIMEOUT) -> dict:
    """Lee hasta el primer mensaje de ese tipo. Los demás se descartan."""
    async with asyncio.timeout(timeout):
        while True:
            message = await recv(ws, timeout)
            if message.get("type") == kind:
                return message


async def recv_lan(ws, connected: bool, timeout: float = TIMEOUT) -> dict:
    async with asyncio.timeout(timeout):
        while True:
            message = await recv_type(ws, "lan", timeout)
            if message["connected"] is connected and (connected or message.get("message")):
                return message


async def silent(ws, timeout: float = 0.5) -> bool:
    """True si no llega nada en `timeout` segundos."""
    try:
        await asyncio.wait_for(ws.recv(), timeout)
    except TimeoutError:
        return True
    return False


def client_tls() -> ssl.SSLContext:
    """Cliente sin verificar: para pegarle al anfitrión directo, como lo haría un intruso."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


@contextlib.asynccontextmanager
async def running_host(hub: Hub, pairing: dict):
    hub.bind(asyncio.get_running_loop())
    pump = asyncio.create_task(hub.pump())
    try:
        async with serve(
            lambda s: handle(hub, s, pairing["token"]),
            pairing["host"], pairing["port"], max_size=64 * 1024,
            **lan.host_options(lan.LAN_DIR),
        ):
            yield
    finally:
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)


@contextlib.asynccontextmanager
async def viewer_window(pairing: dict | None, problem: str | None = None):
    """Levanta el sidecar del visor y devuelve el socket de su ventana local."""
    async with serve(lambda s: serve_viewer(s, pairing, problem), "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            yield ws


@contextlib.asynccontextmanager
async def direct(pairing: dict, token: str | None = None):
    """Conexión al anfitrión saltándose el puente, ya emparejada si se da el token."""
    async with connect(pairing["url"], ssl=client_tls(), proxy=None) as ws:
        if token is not None:
            await ws.send(token)
            assert await asyncio.wait_for(ws.recv(), TIMEOUT) == "paired"
        yield ws


async def closed_with(ws, code: int) -> str:
    with pytest.raises(ConnectionClosed) as info:
        for _ in range(10):
            await asyncio.wait_for(ws.recv(), TIMEOUT)
    assert info.value.rcvd is not None and info.value.rcvd.code == code
    return info.value.rcvd.reason


serve_viewer = lan.serve_viewer


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def pairing(workdir: Path, free_port: int) -> dict:
    lan.create_pairing("127.0.0.1", free_port)
    return lan.load_pairing(Path("data/lan/pair.json"))


@pytest.fixture
def hub(workdir: Path, pairing: dict) -> Hub:
    hub = Hub(workdir / "data" / "test.sqlite", workdir / "config" / "prompts.yaml")
    create_session(hub._conn, "s1", 1_700_000_000.0)
    upsert_segment(hub._conn, "s1", "sys", 0, 0.0, 1.5, "hola desde el anfitrión", "es", "confirmed")
    upsert_segment(hub._conn, "s1", "mic", 0, 2.0, 3.0, "respuesta local", "es", "confirmed")
    return hub


# ------------------------------------------------------------------ visor por el puente


def test_visor_lee_sesiones_y_transcripcion(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), viewer_window(pairing) as ws:
            await recv_lan(ws, connected=True)
            snapshot = await recv_type(ws, "state")
            assert snapshot["snapshot"] is True and snapshot["running"] is False

            await ws.send(json.dumps({"type": "sessions"}))
            sessions = await recv_type(ws, "sessions")
            assert [row["id"] for row in sessions["rows"]] == ["s1"]
            assert sessions["rows"][0]["segmentos"] == 2

            await ws.send(json.dumps({"type": "transcript", "session_id": "s1"}))
            transcript = await recv_type(ws, "transcript")
            assert {row["text"] for row in transcript["rows"]} == {
                "hola desde el anfitrión", "respuesta local",
            }
            answers = await recv_type(ws, "answers")
            assert answers == {"type": "answers", "session_id": "s1", "rows": []}

            await ws.send(json.dumps({"type": "search", "q": "anfitrión"}))
            found = await recv_type(ws, "search_result")
            assert [row["text"] for row in found["rows"]] == ["hola desde el anfitrión"]

    run(scenario())


def test_visor_recibe_catalogo_de_prompts(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), viewer_window(pairing) as ws:
            await recv_lan(ws, connected=True)
            first = await recv(ws)
            assert first["type"] == "prompts" and first["templates"]
            assert (await recv(ws))["type"] == "state"

    run(scenario())


def test_puente_descarta_escrituras_sin_cortar(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), viewer_window(pairing) as ws:
            await recv_lan(ws, connected=True)
            await recv_type(ws, "state")
            for kind in ("start", "stop", "models", "modelo_clave", "screen_share"):
                await ws.send(json.dumps({"type": kind}))
            await ws.send("esto no es json")
            assert await silent(ws)
            assert hub._running is False

            # La conexión sigue viva y lee.
            await ws.send(json.dumps({"type": "sessions"}))
            assert (await recv_type(ws, "sessions"))["rows"]

    run(scenario())


def test_solo_llegan_eventos_compartidos(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), viewer_window(pairing) as ws:
            await recv_lan(ws, connected=True)
            await recv_type(ws, "state")

            assert "status" not in lan.SHARED_EVENTS
            hub.emit("status", message="no debería salir de la máquina")
            hub.emit("segment", session_id="s1", track="sys", turn=1, text="en vivo")
            event = await recv(ws)
            assert event["type"] == "segment" and event["text"] == "en vivo"

            hub.emit("answer_saved", session_id="s1")
            assert (await recv(ws))["type"] == "answer_saved"

    run(scenario())


def test_huella_distinta_no_manda_el_token(hub: Hub, pairing: dict) -> None:
    tokens: list[str] = []

    async def spy(socket) -> None:
        with contextlib.suppress(ConnectionClosed):
            async for raw in socket:
                tokens.append(raw)

    async def scenario() -> None:
        # Un anfitrión falso con otro certificado en la misma dirección: el visor tiene
        # que cortar antes de mandar nada.
        other = Path("otro")
        other.mkdir()
        await asyncio.to_thread(
            lan.subprocess.run,
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
             "-nodes", "-subj", "/CN=impostor", "-days", "1",
             "-keyout", str(other / "key.pem"), "-out", str(other / "cert.pem")],
            check=True, capture_output=True,
        )
        async with serve(spy, pairing["host"], pairing["port"], **lan.host_options(other)):
            async with viewer_window(pairing) as ws:
                message = await recv_lan(ws, connected=False)
                assert "no coincide" in message["message"]
        assert tokens == []

    run(scenario())


def test_visor_espera_y_reconecta_al_anfitrion(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with viewer_window(pairing) as ws:
            first = await recv(ws)
            assert first == {"type": "lan", "connected": False, "message": None}
            searching = await recv_lan(ws, connected=False)
            assert "Buscando" in searching["message"]

            async with running_host(hub, pairing):
                await recv_lan(ws, connected=True)
                await recv_type(ws, "state")

            # Se cae el anfitrión: vuelve a buscar.
            await recv_lan(ws, connected=False)

            async with running_host(hub, pairing):
                await recv_lan(ws, connected=True)

    run(scenario())


def test_visor_sin_enlace_valido_explica_y_no_conecta() -> None:
    async def scenario() -> None:
        async with viewer_window(None, "viewer.json: la URL debe ser wss://IP:puerto.") as ws:
            message = await recv(ws)
            assert message["connected"] is False
            assert "wss://IP:puerto" in message["message"]
            assert await silent(ws, 1.5)

    run(scenario())


# ------------------------------------------------------------------ anfitrión directo


def test_token_invalido_se_rechaza(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing) as ws:
            await ws.send("x" * len(pairing["token"]))
            assert await closed_with(ws, 1008) == "Enlace LAN inválido"
        assert not hub._clients

    run(scenario())


def test_primer_mensaje_binario_se_rechaza(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing) as ws:
            await ws.send(pairing["token"].encode())
            assert await closed_with(ws, 1008) == "Enlace LAN inválido"

    run(scenario())


@pytest.mark.parametrize(
    "kind", ["start", "stop", "models", "modelo_clave", "modelos_guardar", "screen_share", None]
)
def test_anfitrion_corta_escrituras(hub: Hub, pairing: dict, kind: str | None) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing, pairing["token"]) as ws:
            await recv_type(ws, "state")
            await ws.send(json.dumps({"type": kind}))
            assert await closed_with(ws, 1008) == "El visor LAN sólo puede leer y pedir respuestas"
        assert hub._running is False

    run(scenario())


def test_anfitrion_corta_json_invalido(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing, pairing["token"]) as ws:
            await recv_type(ws, "state")
            await ws.send("{roto")
            assert await closed_with(ws, 1008) == "Mensaje inválido"

    run(scenario())


def test_anfitrion_limita_tamano_de_mensaje(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing, pairing["token"]) as ws:
            await recv_type(ws, "state")
            await ws.send(json.dumps({"type": "search", "q": "x" * 70_000}))
            await closed_with(ws, 1009)

    run(scenario())


# ------------------------------------------------------------------ pantalla (ADR-052)


@pytest.fixture
def fake_screen(monkeypatch: pytest.MonkeyPatch):
    """La captura real queda fuera: cada frame es un color distinto, a 20 por segundo."""
    from PIL import Image

    from src.ui import server

    colors = iter(range(10_000))

    def grab():
        value = next(colors) % 256
        return (64, 36), Image.new("RGB", (64, 36), (value, 0, 0)).tobytes("raw", "BGRX")

    real = server.ScreenShare
    monkeypatch.setattr(server, "ScreenShare", lambda on_frame, on_error, source=None: real(on_frame, on_error, fps=20, grab=grab))
    monkeypatch.setattr(server, "screen_blocker", lambda: None)


async def recv_frame(ws, timeout: float = TIMEOUT) -> bytes:
    async with asyncio.timeout(timeout):
        while True:
            message = await ws.recv()
            if isinstance(message, bytes):
                return message


async def recv_screen(ws, sharing: bool) -> dict:
    async with asyncio.timeout(TIMEOUT):
        while True:
            message = await ws.recv()
            if isinstance(message, str):
                data = json.loads(message)
                if data.get("type") == "screen" and data["sharing"] is sharing:
                    return data


@pytest.mark.usefixtures("fake_screen")
def test_pantalla_llega_al_visor_por_el_puente(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        hub.lan_host = True
        async with running_host(hub, pairing), viewer_window(pairing) as ws:
            await recv_lan(ws, connected=True)
            snapshot = await recv_type(ws, "state")
            assert snapshot["screen"] is False

            await asyncio.to_thread(hub.set_screen_share, True)
            await recv_screen(ws, sharing=True)
            first = await recv_frame(ws)
            second = await recv_frame(ws)
            assert first[:2] == second[:2] == b"\xff\xd8" and first != second

            await asyncio.to_thread(hub.set_screen_share, False)
            await recv_screen(ws, sharing=False)

    run(scenario())


@pytest.mark.usefixtures("fake_screen")
def test_visor_que_entra_tarde_recibe_el_ultimo_frame(hub: Hub, pairing: dict) -> None:
    async def scenario() -> None:
        hub.lan_host = True
        async with running_host(hub, pairing):
            await asyncio.to_thread(hub.set_screen_share, True)
            await asyncio.sleep(0.3)
            # La imagen deja de cambiar: sin el último frame guardado, el visor nuevo
            # vería negro hasta el próximo cambio.
            await asyncio.to_thread(hub._screen.stop)
            async with viewer_window(pairing) as ws:
                await recv_lan(ws, connected=True)
                snapshot = await recv_type(ws, "state")
                assert snapshot["screen"] is False  # el hilo ya paró
                assert (await recv_frame(ws))[:2] == b"\xff\xd8"

    run(scenario())


def test_ventana_local_no_recibe_frames(hub: Hub, pairing: dict) -> None:
    from src.ui.server import Client

    class Sock:
        async def send(self, _message) -> None: ...

    local, remote = Client(Sock(), remote=False), Client(Sock(), remote=True)

    async def scenario() -> None:
        hub.bind(asyncio.get_running_loop())
        hub._clients |= {local, remote}
        hub._screen = object()  # compartiendo
        hub._push_frame(hub._screen, b"\xff\xd8uno")
        hub._push_frame(hub._screen, b"\xff\xd8dos")
        assert local._frame is None
        # El visor lento se queda sólo con el último: no hay cola de JPEG.
        assert remote._frame == b"\xff\xd8dos"
        hub._screen = None

    run(scenario())


def test_compartir_pantalla_exige_enlace_activo(hub: Hub) -> None:
    hub.lan_host = False
    with pytest.raises(RuntimeError, match="enlace LAN activo"):
        hub.set_screen_share(True)


def test_compartir_pantalla_sin_permiso_de_macos(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.ui import server

    monkeypatch.setattr(server, "screen_blocker", lambda: MAC_DENIED)
    hub.lan_host = True
    with pytest.raises(RuntimeError, match="Grabación de pantalla"):
        hub.set_screen_share(True)
    assert hub.screen_sharing is False


# ------------------------------------------------------------------ arranque (main_async)


@contextlib.asynccontextmanager
async def sidecar(workdir: Path, port: int):
    task = asyncio.create_task(
        main_async(workdir / "data" / "app.sqlite", workdir / "config" / "prompts.yaml", port)
    )
    try:
        async with asyncio.timeout(15):
            while True:
                try:
                    async with connect(f"ws://127.0.0.1:{port}") as ws:
                        yield ws
                        return
                except OSError:
                    if task.done():
                        task.result()
                    await asyncio.sleep(0.1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_sidecar_con_viewer_json_roto_no_se_cae(workdir: Path, app_port: int) -> None:
    folder = Path("data/lan")
    folder.mkdir(parents=True)
    (folder / "viewer.json").write_text('{"url": "http://x"}', encoding="utf-8")

    async def scenario() -> None:
        async with sidecar(workdir, app_port) as ws:
            message = await recv(ws)
            assert message["type"] == "lan" and message["connected"] is False
            assert "wss://IP:puerto" in message["message"]

    run(scenario())


def test_sidecar_avisa_si_no_puede_compartir(workdir: Path, app_port: int) -> None:
    lan.create_pairing("10.250.250.250", 18999)  # una IP que no es de esta máquina

    async def scenario() -> None:
        async with sidecar(workdir, app_port) as ws:
            error = await recv_type(ws, "error")
            assert error["code"] == "lan"
            assert "No se pudo compartir por LAN" in error["message"]
            # La app local sigue funcionando.
            await ws.send(json.dumps({"type": "sessions"}))
            assert (await recv_type(ws, "sessions"))["rows"] == []

    run(scenario())


def test_sidecar_anfitrion_comparte(workdir: Path, app_port: int, pairing: dict) -> None:
    async def scenario() -> None:
        async with sidecar(workdir, app_port) as local:
            await recv_type(local, "state")
            async with viewer_window(pairing) as ws:
                await recv_lan(ws, connected=True)
                await recv_type(ws, "state")

    run(scenario())


# ------------------------------------------------------ pedidos al LLM desde el visor


@contextlib.asynccontextmanager
async def local_window(hub: Hub):
    """La ventana del propio anfitrión, conectada a su socket local."""
    async with serve(lambda s: handle(hub, s), "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await recv_type(ws, "state")
            yield ws


@pytest.fixture
def fake_llm(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """El LLM queda fuera: contesta al toque y anota qué le pidieron."""
    asked: list[dict] = []

    def ask(payload: dict) -> dict:
        asked.append(payload)
        hub.emit("answer_start", session_id="s1", template=payload["template"], req=payload["req"])
        hub.emit("answer_chunk", session_id="s1", text="Hola ")
        return {"id": 1, "session_id": "s1", "template": payload["template"],
                "text": "Hola desde el anfitrión", "req": payload["req"]}

    monkeypatch.setattr(hub, "ask", ask)
    return asked


def test_visor_pide_respuesta_y_llega_a_las_dos_ventanas(
    hub: Hub, pairing: dict, fake_llm: list[dict]
) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), local_window(hub) as host_ws, \
                viewer_window(pairing) as viewer_ws:
            await recv_lan(viewer_ws, connected=True)
            await recv_type(viewer_ws, "state")
            await viewer_ws.send(json.dumps({
                "type": "ask", "req": "r1", "template": "responder", "session_id": "s1",
                "keys": [{"track": "sys", "turn_index": 0}],
            }))
            for ws in (viewer_ws, host_ws):
                start = await recv_type(ws, "answer_start")
                assert start["req"] == "r1"
                assert (await recv_type(ws, "answer_chunk"))["text"] == "Hola "
                answer = await recv_type(ws, "answer")
                assert answer["req"] == "r1" and answer["text"] == "Hola desde el anfitrión"
                assert (await recv_type(ws, "answer_saved"))["session_id"] == "s1"
            assert fake_llm[0]["template"] == "responder"
            assert hub._running is False

    run(scenario())


def test_visor_sigue_leyendo_mientras_el_llm_escribe(
    hub: Hub, pairing: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    release = threading.Event()

    def slow_ask(payload: dict) -> dict:
        release.wait(5)
        return {"id": 1, "session_id": "s1", "template": "responder", "text": "listo",
                "req": payload["req"]}

    monkeypatch.setattr(hub, "ask", slow_ask)

    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing, pairing["token"]) as ws:
            await recv_type(ws, "state")
            await ws.send(json.dumps({"type": "ask", "req": "r1", "template": "responder"}))
            await ws.send(json.dumps({"type": "sessions"}))
            assert (await recv_type(ws, "sessions"))["rows"]
            release.set()
            assert (await recv_type(ws, "answer"))["text"] == "listo"

    run(scenario())


def test_fallo_del_llm_saca_la_tarjeta_en_todas_las_ventanas(
    hub: Hub, pairing: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(payload: dict) -> dict:
        hub.emit("answer_start", session_id="s1", template="responder", req=payload["req"])
        raise RuntimeError("el modelo no responde")

    monkeypatch.setattr(hub, "ask", broken)

    async def scenario() -> None:
        async with running_host(hub, pairing), local_window(hub) as host_ws, \
                viewer_window(pairing) as viewer_ws:
            await recv_lan(viewer_ws, connected=True)
            await viewer_ws.send(json.dumps({"type": "ask", "req": "r9", "template": "responder"}))
            error = await recv_type(viewer_ws, "error")
            assert error["req"] == "r9" and "no responde" in error["message"]
            assert (await recv_type(host_ws, "answer_failed"))["req"] == "r9"

    run(scenario())


def test_visor_no_llena_la_fila_del_anfitrion(
    hub: Hub, pairing: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from src.ui import server

    release = threading.Event()
    monkeypatch.setattr(hub, "ask", lambda payload: release.wait(5) or {
        "id": 1, "session_id": "s1", "template": "t", "text": "", "req": payload["req"]})

    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing, pairing["token"]) as ws:
            await recv_type(ws, "state")
            for index in range(server.MAX_REMOTE_PENDING + 1):
                await ws.send(json.dumps({"type": "ask", "req": f"r{index}", "template": "t"}))
            error = await recv_type(ws, "error")
            assert error["req"] == f"r{server.MAX_REMOTE_PENDING}"
            assert "demasiados pedidos" in error["message"]
            release.set()

    run(scenario())


# ------------------------------------------------------ el modelo mira la pantalla (ADR-055)


@pytest.fixture
def vision_llm(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """`hub.ask` de verdad; afuera quedan la captura y la llamada HTTP al modelo."""
    from src.llm import bridge, providers
    from src.ui import server

    calls: list[dict] = []

    def fake_run(spec, prompt, on_chunk=None, timeout_s=120.0, images=()):
        calls.append({"spec": spec.id, "prompt": prompt, "images": list(images)})
        if on_chunk:
            on_chunk("En pantalla ")
        return "En pantalla hay una planilla."

    monkeypatch.setattr(server, "grab_still", lambda source=None: b"JPEG-DE-PRUEBA")
    monkeypatch.setattr(bridge, "available", lambda spec: True)
    monkeypatch.setattr(providers, "ve_imagenes", lambda spec: spec.tipo == "ollama")
    monkeypatch.setattr(providers, "run", fake_run)
    return calls


async def recv_text_type(ws, kind: str) -> dict:
    """Como `recv_type`, salteando los frames de la pantalla que llegan en el medio."""
    async with asyncio.timeout(TIMEOUT):
        while True:
            message = await ws.recv()
            if isinstance(message, str) and json.loads(message).get("type") == kind:
                return json.loads(message)


def screen_ask(req: str, **extra: Any) -> str:
    return json.dumps({"type": "ask", "req": req, "template": "pantalla", "session_id": "s1",
                       "keys": [], **extra})


def test_anfitrion_pide_que_el_modelo_mire_su_pantalla(hub: Hub, vision_llm: list[dict]) -> None:
    async def scenario() -> None:
        hub.bind(asyncio.get_running_loop())
        pump = asyncio.create_task(hub.pump())
        try:
            async with local_window(hub) as ws:
                await ws.send(screen_ask("p1", pregunta="¿Qué número está resaltado?"))
                start = await recv_type(ws, "answer_start")
                assert start["template"] == "pantalla" and start["local"] is True
                answer = await recv_type(ws, "answer")
                assert answer["text"] == "En pantalla hay una planilla."
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    run(scenario())
    call = vision_llm[0]
    assert call["images"] == [b"JPEG-DE-PRUEBA"]
    # Va lo último que se dijo y la pregunta escrita.
    assert "hola desde el anfitrión" in call["prompt"]
    assert "¿Qué número está resaltado?" in call["prompt"]
    assert call["spec"] == "ollama"


def test_ampliar_la_pantalla_sin_frases_razona_sobre_la_corta(
    hub: Hub, vision_llm: list[dict]
) -> None:
    """La larga sale aunque no se haya dicho nada: va sobre la captura. Ver ADR-056."""

    async def scenario() -> None:
        hub.bind(asyncio.get_running_loop())
        pump = asyncio.create_task(hub.pump())
        try:
            async with local_window(hub) as ws:
                await ws.send(json.dumps({
                    "type": "ask", "req": "p5", "template": "pantalla_ampliar",
                    "session_id": "s1", "keys": [], "cli": None,
                    "respuesta": "Usar un hash map: O(n).",
                    "pregunta": "Resolvé el challenge",
                }))
                answer = await recv_type(ws, "answer")
                assert answer["template"] == "pantalla_ampliar"
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    run(scenario())
    call = vision_llm[0]
    assert call["images"] == [b"JPEG-DE-PRUEBA"]
    assert call["spec"] == "ollama-razonando"
    assert "Usar un hash map: O(n)." in call["prompt"]
    assert "Resolvé el challenge" in call["prompt"]


def test_visor_no_puede_pedir_la_pantalla_si_no_se_comparte(
    hub: Hub, pairing: dict, vision_llm: list[dict]
) -> None:
    async def scenario() -> None:
        async with running_host(hub, pairing), direct(pairing, pairing["token"]) as ws:
            await recv_type(ws, "state")
            # Decir que viene de la ventana local no sirve: lo decide el socket.
            await ws.send(screen_ask("p2", remoto=False))
            error = await recv_type(ws, "error")
            assert error["req"] == "p2" and "no está compartiendo" in error["message"]

    run(scenario())
    assert vision_llm == []


def test_visor_pide_la_pantalla_mientras_se_comparte(
    hub: Hub, pairing: dict, vision_llm: list[dict], fake_screen: None
) -> None:
    async def scenario() -> None:
        hub.lan_host = True
        async with running_host(hub, pairing), local_window(hub) as host_ws, \
                viewer_window(pairing) as viewer_ws:
            await recv_lan(viewer_ws, connected=True)
            await asyncio.to_thread(hub.set_screen_share, True)
            await recv_screen(viewer_ws, True)
            await viewer_ws.send(screen_ask("p3"))
            for ws in (viewer_ws, host_ws):
                answer = await recv_text_type(ws, "answer")
                assert answer["req"] == "p3" and answer["template"] == "pantalla"
            await asyncio.to_thread(hub.set_screen_share, False)

    run(scenario())
    from src.ui import server

    # Sin pregunta escrita, va la de siempre.
    assert server.PREGUNTA_PANTALLA in vision_llm[0]["prompt"]


def test_sin_modelo_local_que_vea_no_se_manda_la_pantalla(
    hub: Hub, vision_llm: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.llm import providers

    monkeypatch.setattr(providers, "ve_imagenes", lambda spec: False)

    async def scenario() -> None:
        hub.bind(asyncio.get_running_loop())
        async with local_window(hub) as ws:
            await ws.send(screen_ask("p4"))
            error = await recv_type(ws, "error")
            assert error["code"] == "sin_modelo" and "modelo local" in error["message"]

    run(scenario())
    assert vision_llm == []


def test_la_pantalla_contesta_en_el_idioma_de_la_reunion(hub: Hub, vision_llm: list[dict]) -> None:
    """En una entrevista en inglés la solución se dice en inglés, aunque yo lea español."""
    for index in range(1, 4):
        upsert_segment(hub._conn, "s1", "sys", index, 10.0 + index, 11.0 + index,
                       "Given an array of meetings, merge the overlapping ones.", "en", "confirmed")

    async def scenario() -> None:
        hub.bind(asyncio.get_running_loop())
        pump = asyncio.create_task(hub.pump())
        try:
            async with local_window(hub) as ws:
                await ws.send(screen_ask("p9", idioma="auto", propio="español"))
                await recv_type(ws, "answer")
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    run(scenario())
    assert "inglés" in vision_llm[0]["prompt"]


def test_sin_pantallas_usa_el_ultimo_cuadro_compartido(
    hub: Hub, vision_llm: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mientras macOS reconfigura las pantallas, mss puede no dar ninguna."""
    from src.ui import server

    def sin_pantallas(source=None) -> bytes:
        raise RuntimeError("Region has zero or negative size")

    monkeypatch.setattr(server, "grab_still", sin_pantallas)
    hub._screen_frame = b"CUADRO-COMPARTIDO"

    async def scenario() -> None:
        hub.bind(asyncio.get_running_loop())
        pump = asyncio.create_task(hub.pump())
        try:
            async with local_window(hub) as ws:
                await ws.send(screen_ask("p10"))
                await recv_text_type(ws, "answer")
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    run(scenario())
    assert vision_llm[0]["images"] == [b"CUADRO-COMPARTIDO"]
