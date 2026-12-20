"""Captura de pantalla para el visor LAN (ADR-052), sin tocar la pantalla real."""

from __future__ import annotations

import threading
import time

import pytest
from PIL import Image

from src.screen import capture


def shot(color: tuple[int, int, int], size: tuple[int, int] = (320, 180)):
    return size, Image.new("RGB", size, color).tobytes("raw", "BGRX")


def test_encode_da_jpeg_reducido() -> None:
    size, bgra = shot((10, 120, 200), (3200, 1800))
    jpeg, _ = capture.encode(size, bgra)
    assert jpeg[:2] == b"\xff\xd8"
    from io import BytesIO

    assert max(Image.open(BytesIO(jpeg)).size) == capture.MAX_SIDE


def test_huella_igual_para_la_misma_imagen_y_distinta_si_cambia() -> None:
    _, a = capture.encode(*shot((0, 0, 0)))
    _, b = capture.encode(*shot((0, 0, 0)))
    _, c = capture.encode(*shot((255, 255, 255)))
    assert a == b != c


class Recorder:
    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.errors: list[str] = []
        self.event = threading.Event()

    def frame(self, jpeg: bytes) -> None:
        self.frames.append(jpeg)
        self.event.set()

    def error(self, message: str) -> None:
        self.errors.append(message)
        self.event.set()


def run_share(grab, fps: float = 50.0, seconds: float = 0.4) -> Recorder:
    recorder = Recorder()
    share = capture.ScreenShare(recorder.frame, recorder.error, fps=fps, grab=grab)
    share.start()
    time.sleep(seconds)
    share.stop()
    assert not share.running
    return recorder


def test_solo_manda_cuando_la_imagen_cambia() -> None:
    frames = iter([shot((0, 0, 0))] * 5 + [shot((255, 0, 0))] * 100)
    recorder = run_share(lambda: next(frames))
    assert len(recorder.frames) == 2
    assert recorder.errors == []


def test_reenvia_cada_tanto_aunque_no_cambie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "REFRESH_S", 0.1)
    recorder = run_share(lambda: shot((0, 0, 0)), seconds=0.45)
    assert 3 <= len(recorder.frames) <= 6


def test_fallo_de_captura_se_avisa_y_corta() -> None:
    def broken():
        raise OSError("sin pantalla")

    recorder = run_share(broken)
    assert recorder.frames == []
    assert len(recorder.errors) == 1 and "sin pantalla" in recorder.errors[0]


def test_permiso_fuera_de_macos_no_aplica(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture.sys, "platform", "linux")
    assert capture.screen_permission() is None


@pytest.mark.parametrize(
    ("env", "blocked"),
    [
        ({"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, True),
        ({"WAYLAND_DISPLAY": "wayland-0"}, True),
        ({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, False),
        # Sesión X11 que heredó WAYLAND_DISPLAY: manda XDG_SESSION_TYPE.
        ({"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0"}, False),
        ({"DISPLAY": ":99"}, False),
    ],
)
def test_wayland_bloquea_la_captura_en_linux(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], blocked: bool
) -> None:
    monkeypatch.setattr(capture.sys, "platform", "linux")
    assert (capture.screen_blocker(env) == capture.WAYLAND) is blocked


def test_sin_permiso_de_macos_bloquea(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture.sys, "platform", "darwin")
    monkeypatch.setattr(capture, "screen_permission", lambda: False)
    assert capture.screen_blocker() == capture.MAC_DENIED
    monkeypatch.setattr(capture, "screen_permission", lambda: True)
    assert capture.screen_blocker() is None
