"""Captura de la pantalla del anfitrión para mandarla al visor LAN. Ver ADR-052.

No es video: son JPEG a 1-2 por segundo, y sólo cuando la imagen cambió. Alcanza para
seguir slides, documentos y código que se comparten en la reunión, y entra por el mismo
WebSocket cifrado del enlace sin códec ni otra ruta de red.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import sys
import threading
import time
from collections.abc import Callable

log = logging.getLogger(__name__)

FPS = 2.0
MAX_SIDE = 1600  # px del lado mayor: legible en una pantalla normal, ~30-150 KB por frame
QUALITY = 70
# Aunque la imagen no cambie, se reenvía cada tanto: un visor que se perdió un frame
# por estar ocupado se pone al día solo.
REFRESH_S = 10.0


def screen_permission() -> bool | None:
    """macOS: True si el proceso tiene permiso de grabación de pantalla. None en el resto.

    Sin permiso macOS no falla: devuelve el fondo de pantalla sin ventanas. Hay que
    preguntarlo antes para poder decirlo.
    """
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        import ctypes.util

        graphics = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics"))
        graphics.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        if graphics.CGPreflightScreenCaptureAccess():
            return True
        # Muestra el diálogo del sistema la primera vez; después sólo responde.
        graphics.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        return bool(graphics.CGRequestScreenCaptureAccess())
    except (OSError, AttributeError):
        return None


MAC_DENIED = (
    "macOS no dio permiso para grabar la pantalla. Actívalo en Configuración "
    "del Sistema > Privacidad y seguridad > Grabación de pantalla y audio, "
    "y reinicia la app."
)
WAYLAND = (
    "Compartir la pantalla todavía no funciona en una sesión Wayland de Linux. Cierra "
    "sesión y entra con \"Ubuntu en Xorg\" (o el equivalente X11 de tu escritorio)."
)


def screen_blocker(env: dict[str, str] | None = None) -> str | None:
    """Por qué no se puede capturar la pantalla en este equipo, o None si se puede.

    En Wayland no hay captura directa: sólo el portal de escritorio, con diálogo y
    PipeWire. `mss` habla con X11, y bajo XWayland ve negro o falla (ADR-053).
    """
    if sys.platform.startswith("linux"):
        env = os.environ if env is None else env
        if env.get("XDG_SESSION_TYPE") == "wayland" or (
            env.get("WAYLAND_DISPLAY") and env.get("XDG_SESSION_TYPE") != "x11"
        ):
            return WAYLAND
        return None
    if screen_permission() is False:
        return MAC_DENIED
    return None


def encode(shot_size: tuple[int, int], bgra: bytes, max_side: int = MAX_SIDE,
           quality: int = QUALITY) -> tuple[bytes, bytes]:
    """JPEG reducido y una huella barata para saber si la imagen cambió."""
    from PIL import Image

    image = Image.frombytes("RGB", shot_size, bgra, "raw", "BGRX")
    image.thumbnail((max_side, max_side))
    # La huella sale de una miniatura en grises: ignora el ruido del JPEG y cuesta nada.
    fingerprint = hashlib.blake2b(image.convert("L").resize((96, 54)).tobytes(),
                                  digest_size=16).digest()
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality, optimize=False)
    return buffer.getvalue(), fingerprint


class ScreenShare:
    """Hilo que captura un monitor y entrega cada JPEG nuevo a `on_frame`.

    `on_frame` y `on_error` se llaman desde el hilo de captura.
    """

    def __init__(
        self,
        on_frame: Callable[[bytes], None],
        on_error: Callable[[str], None],
        fps: float = FPS,
        monitor: int = 1,
        grab: Callable[[], tuple[tuple[int, int], bytes]] | None = None,
    ) -> None:
        self._on_frame = on_frame
        self._on_error = on_error
        self._interval = 1.0 / fps
        self._monitor = monitor
        self._grab = grab
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="screen-share", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._thread = None

    def _grabber(self) -> tuple[Callable[[], tuple[tuple[int, int], bytes]], Callable[[], None]]:
        if self._grab is not None:
            return self._grab, lambda: None
        import mss

        screen = mss.MSS()
        monitors = screen.monitors
        # monitors[0] es el lienzo de todos juntos; 1 en adelante, cada pantalla.
        index = self._monitor if 0 < self._monitor < len(monitors) else 1
        area = monitors[index]

        def grab() -> tuple[tuple[int, int], bytes]:
            shot = screen.grab(area)
            return shot.size, shot.bgra

        return grab, screen.close

    def _run(self) -> None:
        try:
            grab, close = self._grabber()
        except Exception as exc:  # noqa: BLE001 — sin pantalla (Wayland, SSH): se avisa
            log.exception("no se pudo abrir la captura de pantalla")
            self._on_error(f"No se pudo capturar la pantalla: {exc}")
            return
        last_print = b""
        last_sent = 0.0
        try:
            while not self._stop.is_set():
                began = time.monotonic()
                try:
                    size, bgra = grab()
                    jpeg, fingerprint = encode(size, bgra)
                except Exception as exc:  # noqa: BLE001
                    log.exception("fallo capturando la pantalla")
                    self._on_error(f"La captura de pantalla se cortó: {exc}")
                    return
                if fingerprint != last_print or began - last_sent >= REFRESH_S:
                    self._on_frame(jpeg)
                    last_print, last_sent = fingerprint, began
                self._stop.wait(max(0.0, self._interval - (time.monotonic() - began)))
        finally:
            close()


# La captura que se le pasa al modelo, distinta de la que viaja al visor: una sola, más
# grande y con menos compresión. El modelo tiene que poder leer el texto de la pantalla,
# y el JPEG del visor (1600 px, calidad 70) lo deja borroso. Ver ADR-055.
STILL_MAX_SIDE = 2048
STILL_QUALITY = 85


def grab_still(
    monitor: int = 1,
    grab: Callable[[], tuple[tuple[int, int], bytes]] | None = None,
) -> bytes:
    """Un JPEG de la pantalla entera, ahora. Levanta si no se puede capturar."""
    problem = screen_blocker()
    if problem:
        raise RuntimeError(problem)
    if grab is None:
        import mss

        with mss.MSS() as screen:
            monitors = screen.monitors
            shot = screen.grab(monitors[monitor if 0 < monitor < len(monitors) else 1])
            size, bgra = shot.size, shot.bgra
    else:
        size, bgra = grab()
    jpeg, _ = encode(size, bgra, max_side=STILL_MAX_SIDE, quality=STILL_QUALITY)
    return jpeg
