"""Elegir qué monitor o ventana se captura. Ver ADR-058. Sin tocar la pantalla real."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from PIL import Image

from src.screen import capture, sources
from src.ui import server
from src.ui.lan import SHARED_EVENTS, VIEWER_REQUESTS


def area(left: int, top: int, width: int = 1920, height: int = 1080) -> dict:
    return {"left": left, "top": top, "width": width, "height": height}


CANVAS = area(-1728, 0, 5568, 1117)
MAIN, LEFT, RIGHT = area(0, 0), area(-1728, 0, 1728, 1117), area(1920, 0)
WINDOW = sources.Source("ventana", (7,), "Docs – prueba", "Google Chrome")


class FakeMss:
    """Pinta cada monitor de un tamaño reconocible: el ancho pedido."""

    monitors = [CANVAS, MAIN, LEFT, RIGHT]
    grabbed: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self) -> None:
        pass

    def grab(self, wanted: dict):
        self.grabbed.append(wanted)
        size = (wanted["width"] // 10, wanted["height"] // 10)
        shot = type("Shot", (), {})()
        shot.size, shot.bgra = size, Image.new("RGB", size).tobytes("raw", "BGRX")
        return shot


@pytest.fixture
def fake_mss(monkeypatch: pytest.MonkeyPatch) -> type[FakeMss]:
    import mss

    monkeypatch.setattr(mss, "MSS", FakeMss)
    monkeypatch.setattr(FakeMss, "monitors", [CANVAS, MAIN, LEFT, RIGHT])
    monkeypatch.setattr(FakeMss, "grabbed", [])
    monkeypatch.setattr(capture, "screen_blocker", lambda: None)
    monkeypatch.setattr(server, "screen_blocker", lambda: None)
    monkeypatch.setattr(capture, "STILL_RETRY_S", 0)
    monkeypatch.setattr(sources, "list_windows", lambda: [])
    return FakeMss


def test_nombres_de_izquierda_a_derecha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources.sys, "platform", "darwin")
    named = sources.name_monitors([CANVAS, MAIN, LEFT, RIGHT])
    assert [s.nombre for s in named] == ["Monitor 1", "Monitor 2 (principal)", "Monitor 3"]
    assert named[0].id == "monitor:-1728,0,1728,1117"


def test_el_monitor_se_reconoce_aunque_cambie_el_orden() -> None:
    source = sources.monitor_source(RIGHT)
    assert sources.find_monitor([CANVAS, RIGHT, MAIN], source) is RIGHT
    assert sources.find_monitor([CANVAS, MAIN], source) is None


def test_captura_el_monitor_elegido(fake_mss: type[FakeMss]) -> None:
    assert capture.grab_still(source=sources.monitor_source(RIGHT))[:2] == b"\xff\xd8"
    assert fake_mss.grabbed == [RIGHT]


def test_monitor_desconectado_no_se_cambia_por_otro(fake_mss: type[FakeMss]) -> None:
    fake_mss.monitors = [CANVAS, MAIN]
    with pytest.raises(sources.SourceGone, match="ya no está conectado"):
        capture.grab_still(source=sources.monitor_source(RIGHT))
    assert fake_mss.grabbed == []


def test_sin_ningun_monitor_no_es_fuente_perdida(fake_mss: type[FakeMss]) -> None:
    # macOS reconfigurando: el servidor puede usar el último cuadro compartido.
    fake_mss.monitors = [CANVAS]
    with pytest.raises(RuntimeError) as failure:
        capture.grab_still(source=sources.monitor_source(RIGHT))
    assert not isinstance(failure.value, sources.SourceGone)


def test_captura_la_ventana_elegida(fake_mss: type[FakeMss], monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def grab(source):
        asked.append(source)
        return (40, 30), bytes(40 * 30 * 4)

    monkeypatch.setattr(capture, "grab_window", grab)
    capture.grab_still(source=WINDOW)
    assert asked == [WINDOW] and fake_mss.grabbed == []


def test_ventana_cerrada_o_id_reusado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources.sys, "platform", "darwin")
    monkeypatch.setattr(sources, "_window_info", lambda *a: [])
    with pytest.raises(sources.SourceGone):
        sources.grab_window(WINDOW)
    monkeypatch.setattr(sources, "_window_info", lambda *a: [{"id": 7, "app": "Mail"}])
    with pytest.raises(sources.SourceGone):
        sources.grab_window(WINDOW)


def test_lista_descarta_paneles_y_ventanas_propias(monkeypatch: pytest.MonkeyPatch) -> None:
    base = {"id": 1, "pid": 999_999, "layer": 0, "app": "Safari", "titulo": "Una", "width": 900, "height": 700}
    monkeypatch.setattr(sources.sys, "platform", "darwin")
    monkeypatch.setattr(sources, "_window_info", lambda *a: [
        base, {**base, "id": 2, "layer": 25}, {**base, "id": 3, "width": 40},
        {**base, "id": 4, "pid": sources.os.getppid()}, {**base, "id": 5, "titulo": ""},
    ])
    assert [(w.id, w.nombre) for w in sources.list_windows()] == [("ventana:1", "Una"), ("ventana:5", "Safari")]


def test_una_ventana_sin_miniatura_no_corta_la_lista(
    fake_mss: type[FakeMss], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "list_windows", lambda: [WINDOW])

    def gone(source, thumb=False):
        raise sources.SourceGone("cerrada")

    monkeypatch.setattr(sources, "grab_window", gone)
    rows = sources.list_sources()
    assert [r["tipo"] for r in rows] == ["monitor"] * 3 + ["ventana"]
    assert all(r["imagen"] for r in rows[:3])
    assert rows[3]["imagen"] == "" and rows[3]["navegador"] is True


# ------------------------------------------------------------------ servidor


def test_el_monitor_se_recuerda_y_la_ventana_no(
    workdir: Path, tmp_path: Path, fake_mss: type[FakeMss], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "list_windows", lambda: [WINDOW])
    monkeypatch.setattr(sources, "grab_window", lambda s, thumb=False: ((4, 4), bytes(64)))
    db = tmp_path / "t.db"
    hub = server.Hub(db)
    assert hub.screen_source()["id"] == ""
    hub.screen_sources()
    right = sources.monitor_source(RIGHT).id
    hub.set_screen_source(right)
    hub.set_screen_source(WINDOW.id)
    assert hub.screen_source()["nombre"] == WINDOW.nombre
    assert server.Hub(db).screen_source()["id"] == right


def test_solo_se_elige_algo_de_la_lista(workdir: Path, tmp_path: Path) -> None:
    with pytest.raises(sources.SourceGone):
        server.Hub(tmp_path / "t.db").set_screen_source("ventana:99")


def test_archivo_roto_vuelve_al_principal(workdir: Path, tmp_path: Path) -> None:
    (tmp_path / "pantalla.json").write_text("{")
    assert server.Hub(tmp_path / "t.db").screen_source()["id"] == ""


def test_fuente_perdida_no_usa_el_ultimo_cuadro(
    workdir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = server.Hub(tmp_path / "t.db")
    hub._screen_frame = b"viejo"

    def gone(**kwargs):
        raise sources.SourceGone("cerrada")

    monkeypatch.setattr(server, "grab_still", gone)
    with pytest.raises(sources.SourceGone):
        hub._still()


def test_cambiar_de_fuente_compartiendo(
    workdir: Path, tmp_path: Path, fake_mss: type[FakeMss]
) -> None:
    hub = server.Hub(tmp_path / "t.db")
    hub.lan_host = True
    hub.screen_sources()
    hub.set_screen_share(True)
    before = hub._screen
    hub._screen_frame = b"viejo"
    try:
        hub.set_screen_source(sources.monitor_source(RIGHT).id)
        assert hub.screen_sharing and hub._screen is not before
        hub._push_frame(before, b"tarde")
        assert hub._screen_frame is None
    finally:
        hub.set_screen_share(False)


def test_se_elige_sin_reunion_y_el_visor_no_se_entera(
    workdir: Path, tmp_path: Path, fake_mss: type[FakeMss]
) -> None:
    assert "screen_source" not in SHARED_EVENTS
    assert not {"screen_source", "screen_sources"} & set(VIEWER_REQUESTS)

    class Window:
        remote = False
        sent: list[dict] = []

        async def send(self, message: str) -> None:
            self.sent.append(json.loads(message))

    async def scenario() -> None:
        hub = server.Hub(tmp_path / "t.db")
        hub.bind(asyncio.get_running_loop())
        # Con un pedido al LLM en curso también se puede elegir.
        async with hub._work:
            await server.dispatch(hub, Window(), {"type": "screen_sources"})
            rows = Window.sent[0]["rows"]
            await server.dispatch(hub, Window(), {"type": "screen_source", "id": rows[0]["id"]})
        assert hub.screen_source()["id"] == rows[0]["id"]

    asyncio.run(asyncio.wait_for(scenario(), 10))
