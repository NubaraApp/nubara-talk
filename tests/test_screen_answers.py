"""El modelo local mira la pantalla del anfitrión. Ver ADR-055.

Sin red ni modelo: se mira qué se le mandaría a cada proveedor, qué modelos pueden
recibir una captura y cómo se arma la captura. Lo que cruza el enlace LAN está en
test_lan_integration.py.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.llm import bridge, providers
from src.llm.models import CliSpec
from src.llm.prompts import load as load_prompts
from src.screen import capture

JPEG = b"\xff\xd8fake-jpeg\xff\xd9"


class FakeResponse:
    def __init__(self, lines: list[str]) -> None:
        self._lines = [line.encode() + b"\n" for line in lines]

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Lo que se le habría mandado al servidor, con una respuesta corta de vuelta."""
    calls: list[dict[str, Any]] = []

    def fake_request(url: str, *, payload=None, headers=None, timeout=30.0, method=""):
        calls.append({"url": url, "payload": payload, "headers": headers})
        if "/api/chat" in url:
            return FakeResponse([json.dumps({"message": {"content": "veo"}, "done": True})])
        if "/chat/completions" in url:
            return FakeResponse(['data: {"choices": [{"delta": {"content": "veo"}}]}', "data: [DONE]"])
        return FakeResponse([
            'data: {"type": "content_block_delta", "delta": {"text": "veo"}}',
        ])

    monkeypatch.setattr(providers, "_request", fake_request)
    return calls


def spec(tipo: str, local: bool = True, **extra: Any) -> CliSpec:
    base = {"ollama": "http://127.0.0.1:11434", "openai": "http://127.0.0.1:1234/v1",
            "anthropic": "https://api.anthropic.com"}.get(tipo, "")
    return CliSpec(id=tipo, tipo=tipo, modelo="m" if tipo != "cli" else "", base_url=base,
                   local=local, **extra)


# ------------------------------------------------------------------ proveedores


def test_ollama_manda_la_imagen_en_base64(sent: list[dict]) -> None:
    assert providers.run(spec("ollama"), "¿qué ves?", images=[JPEG]) == "veo"
    message = sent[0]["payload"]["messages"][0]
    assert message["content"] == "¿qué ves?"
    assert base64.b64decode(message["images"][0]) == JPEG


def test_ollama_sin_imagen_no_manda_el_campo(sent: list[dict]) -> None:
    providers.run(spec("ollama"), "hola")
    assert "images" not in sent[0]["payload"]["messages"][0]


def test_openai_manda_la_imagen_como_data_url(sent: list[dict]) -> None:
    providers.run(spec("openai"), "¿qué ves?", images=[JPEG])
    content = sent[0]["payload"]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "¿qué ves?"}
    url = content[1]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == JPEG


def test_anthropic_manda_la_imagen_antes_del_texto(
    sent: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(providers.keys, "get", lambda *a: "clave")
    providers.run(spec("anthropic", local=False), "¿qué ves?", images=[JPEG])
    content = sent[0]["payload"]["messages"][0]["content"]
    assert content[0]["type"] == "image"
    assert base64.b64decode(content[0]["source"]["data"]) == JPEG
    assert content[-1] == {"type": "text", "text": "¿qué ves?"}


def test_una_cli_no_recibe_imagenes() -> None:
    cli = bridge.LlmCli(spec("cli", command=("echo",)))
    with pytest.raises(bridge.LlmError, match="no puede recibir imágenes"):
        cli.run("hola", images=[JPEG])


# ------------------------------------------------------------------ quién puede ver


def test_solo_modelos_locales_reciben_la_pantalla(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(providers, "ollama_vision", lambda base, modelo: True)
    assert providers.ve_imagenes(spec("ollama")) is True
    assert providers.ve_imagenes(spec("openai")) is True
    # Aunque vea: la captura no sale de la máquina.
    assert providers.ve_imagenes(spec("openai", local=False)) is False
    assert providers.ve_imagenes(spec("anthropic", local=False)) is False
    assert providers.ve_imagenes(spec("cli", command=("claude",))) is False


def test_ollama_sin_vision_no_recibe_la_pantalla(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(providers, "ollama_vision", lambda base, modelo: False)
    assert providers.ve_imagenes(spec("ollama")) is False


def test_ollama_vision_lee_las_capacidades(monkeypatch: pytest.MonkeyPatch) -> None:
    providers._VISION.clear()
    answers = {"gemma4": ["completion", "vision"], "texto": ["completion"]}
    asked: list[str] = []

    class Show(FakeResponse):
        def __init__(self, model: str) -> None:
            self.model = model

        def read(self) -> bytes:
            return json.dumps({"capabilities": answers[self.model]}).encode()

    def fake_request(url, *, payload=None, **kwargs):
        asked.append(payload["model"])
        return Show(payload["model"])

    monkeypatch.setattr(providers, "_request", fake_request)
    assert providers.ollama_vision("http://x", "gemma4") is True
    assert providers.ollama_vision("http://x", "texto") is False
    assert providers.ollama_vision("http://x", "gemma4") is True
    assert asked == ["gemma4", "texto"]  # la segunda vez sale del recuerdo
    providers._VISION.clear()


# ------------------------------------------------------------------ plantilla y captura


def test_plantilla_de_pantalla(workdir: Path) -> None:
    template = load_prompts("config/prompts.yaml").prompts["pantalla"]
    assert template.usa_pantalla is True
    # La pregunta es opcional: no es la plantilla de la barra.
    assert template.usa_pregunta is False
    assert template.etiqueta == "pantalla"
    # Como Responder: corta primero, y la ventana pide sola la larga. Ver ADR-056.
    assert template.ampliar_con == "pantalla_ampliar"


def test_ampliacion_de_pantalla_razona_y_mira_la_captura(workdir: Path) -> None:
    template = load_prompts("config/prompts.yaml").prompts["pantalla_ampliar"]
    assert template.usa_pantalla is True
    assert template.usa_respuesta is True
    assert template.usa_pregunta is False
    assert template.cli == "ollama-razonando"
    assert template.etiqueta == "ampliacion"


def test_captura_fija_en_alta_resolucion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "screen_blocker", lambda: None)
    size = (3000, 1500)
    bgra = Image.new("RGB", size, (10, 20, 30)).tobytes("raw", "BGRX")
    jpeg = capture.grab_still(grab=lambda: (size, bgra))
    image = Image.open(io.BytesIO(jpeg))
    assert image.format == "JPEG"
    assert image.size == (capture.STILL_MAX_SIDE, capture.STILL_MAX_SIDE // 2)


def test_captura_fija_bloqueada_avisa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "screen_blocker", lambda: capture.MAC_DENIED)
    with pytest.raises(RuntimeError, match="Grabación de pantalla"):
        capture.grab_still(grab=lambda: pytest.fail("no debería capturar"))


def test_pick_monitor_sin_pantallas_sueltas_usa_el_lienzo():
    # Mientras macOS reconfigura las pantallas, mss puede listar sólo el lienzo.
    lienzo, una, otra = ({"id": i, "width": 10, "height": 10} for i in range(3))
    assert capture.pick_monitor([lienzo, una, otra], 2) is otra
    assert capture.pick_monitor([lienzo, una], 3) is una
    assert capture.pick_monitor([lienzo], 1) is lienzo
    assert capture.pick_monitor([], 1) is None


def test_pick_monitor_descarta_pantallas_de_tamano_cero():
    vacia = {"left": 0, "top": 0, "width": 0, "height": 0}
    una = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    assert capture.pick_monitor([vacia], 1) is None
    assert capture.pick_monitor([vacia, vacia, una], 1) is una
