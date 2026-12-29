"""Qué se captura: un monitor o una ventana. Ver ADR-058.

Una fuente viaja como texto: `monitor:izq,arriba,ancho,alto` o `ventana:<id>`. El monitor
se reconoce por su lugar en el escritorio y no por su número, porque el orden en que el
sistema los lista cambia al conectar y desconectar pantallas.

Las ventanas sólo en macOS, con las mismas llamadas de CoreGraphics que usa `mss`. Se
capturan por su id, así que salen enteras aunque otra las tape.
"""

from __future__ import annotations

import base64
import ctypes
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

Shot = tuple[tuple[int, int], bytes]

THUMB_SIDE = 480
THUMB_QUALITY = 65
# Más chicas son barras, globos y paneles sueltos, no algo que se quiera explicar.
MIN_WINDOW = (200, 120)
MAX_WINDOWS = 40

BROWSERS = {
    "Google Chrome", "Google Chrome Beta", "Google Chrome Canary", "Chromium", "Safari",
    "Safari Technology Preview", "Firefox", "Firefox Developer Edition", "Microsoft Edge",
    "Brave Browser", "Arc", "Opera", "Vivaldi", "Dia", "Zen", "Comet",
}


class SourceGone(RuntimeError):
    """La fuente elegida ya no está. La ventana abre el selector con este código."""

    code = "sin_fuente"


@dataclass(frozen=True)
class Source:
    tipo: str  # "monitor" | "ventana"
    valor: tuple[int, ...]
    nombre: str = ""
    app: str = ""

    @property
    def id(self) -> str:
        return f"{self.tipo}:{','.join(map(str, self.valor))}"

    def public(self) -> dict[str, str]:
        return {"id": self.id, "tipo": self.tipo, "nombre": self.nombre, "app": self.app}


def monitor_source(area: dict, nombre: str = "") -> Source:
    return Source("monitor", (area["left"], area["top"], area["width"], area["height"]), nombre)


def find_monitor(monitors: list, source: Source) -> dict | None:
    """El monitor elegido en la lista de mss. `monitors[0]` es el lienzo: no cuenta."""
    return next((m for m in monitors[1:] if monitor_source(m).valor == source.valor), None)


def name_monitors(monitors: list) -> list[Source]:
    """Los monitores de izquierda a derecha, con un nombre que diga cuál es cuál."""
    usable = sorted(
        (m for m in monitors[1:] if m.get("width", 0) > 0 and m.get("height", 0) > 0),
        key=lambda m: (m["left"], m["top"]),
    )
    named = []
    for number, area in enumerate(usable, 1):
        nombre = f"Monitor {number}"
        # En macOS y Windows el origen del escritorio es la esquina del principal.
        if not sys.platform.startswith("linux") and area["left"] == 0 and area["top"] == 0:
            nombre += " (principal)"
        named.append(monitor_source(area, nombre))
    return named


def thumbnail(shot: Shot) -> str:
    from src.screen.capture import encode

    jpeg, _ = encode(*shot, max_side=THUMB_SIDE, quality=THUMB_QUALITY)
    return base64.b64encode(jpeg).decode()


def list_sources() -> list[dict[str, Any]]:
    """Todo lo que se puede elegir, con miniatura. Lo que no se pudo capturar va sin ella."""
    import mss

    found: list[dict[str, Any]] = []

    def add(source: Source, grab: Callable[[], Shot], **extra: Any) -> None:
        try:
            image = thumbnail(grab())
        except Exception:  # noqa: BLE001 — una ventana que se cerró recién no corta la lista
            log.warning("sin miniatura de %s", source.id, exc_info=True)
            image = ""
        found.append({**source.public(), "imagen": image, **extra})

    with mss.MSS() as screen:
        for source in name_monitors(screen.monitors):
            area = find_monitor(screen.monitors, source)

            def grab(area: dict = area) -> Shot:
                shot = screen.grab(area)
                return shot.size, shot.bgra

            add(source, grab, detalle=f"{source.valor[2]} × {source.valor[3]}")
    for source in list_windows():
        add(source, lambda s=source: grab_window(s, thumb=True), navegador=source.app in BROWSERS)
    return found


# ------------------------------------------------------------------ ventanas de macOS


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _Size(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _Rect(ctypes.Structure):
    _fields_ = [("origin", _Point), ("size", _Size)]


_ON_SCREEN, _INCLUDING, _NO_DESKTOP = 1, 8, 16
_IGNORE_FRAMING, _OPAQUE, _NOMINAL = 1, 2, 16
_UTF8 = 0x08000100
_libs: tuple[Any, Any] | None = None


def _mac() -> tuple[Any, Any]:
    global _libs
    if _libs is None:
        base = "/System/Library/Frameworks"
        cg = ctypes.CDLL(f"{base}/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL(f"{base}/CoreFoundation.framework/CoreFoundation")
        ptr, size, u32 = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32
        for lib, name, args, result in (
            (cg, "CGWindowListCopyWindowInfo", [u32, u32], ptr),
            (cg, "CGWindowListCreateImage", [_Rect, u32, u32, u32], ptr),
            (cg, "CGRectMakeWithDictionaryRepresentation", [ptr, ptr], ctypes.c_bool),
            (cg, "CGImageGetWidth", [ptr], size),
            (cg, "CGImageGetHeight", [ptr], size),
            (cg, "CGImageGetBytesPerRow", [ptr], size),
            (cg, "CGImageGetBitsPerPixel", [ptr], size),
            (cg, "CGImageGetDataProvider", [ptr], ptr),
            (cg, "CGDataProviderCopyData", [ptr], ptr),
            (cf, "CFArrayGetCount", [ptr], ctypes.c_long),
            (cf, "CFArrayGetValueAtIndex", [ptr, ctypes.c_long], ptr),
            (cf, "CFDictionaryGetValue", [ptr, ptr], ptr),
            (cf, "CFNumberGetValue", [ptr, ctypes.c_long, ptr], ctypes.c_bool),
            (cf, "CFStringGetLength", [ptr], ctypes.c_long),
            (cf, "CFStringGetCString", [ptr, ptr, ctypes.c_long, u32], ctypes.c_bool),
            (cf, "CFDataGetBytePtr", [ptr], ptr),
            (cf, "CFDataGetLength", [ptr], ctypes.c_long),
            (cf, "CFRelease", [ptr], None),
        ):
            function = getattr(lib, name)
            function.argtypes, function.restype = args, result
        _libs = cg, cf
    return _libs


def _window_info(option: int, window: int = 0) -> list[dict[str, Any]]:
    """Las ventanas que da CoreGraphics, de adelante hacia atrás."""
    cg, cf = _mac()

    def value(entry: int, key: str) -> int | None:
        return cf.CFDictionaryGetValue(entry, ctypes.c_void_p.in_dll(cg, key))

    def number(entry: int, key: str) -> int:
        out = ctypes.c_int64(0)
        ref = value(entry, key)
        if ref:
            cf.CFNumberGetValue(ref, 4, ctypes.byref(out))  # kCFNumberSInt64Type
        return out.value

    def text(entry: int, key: str) -> str:
        ref = value(entry, key)
        if not ref:
            return ""
        buffer = ctypes.create_string_buffer(cf.CFStringGetLength(ref) * 4 + 1)
        ok = cf.CFStringGetCString(ref, buffer, len(buffer), _UTF8)
        return buffer.value.decode("utf-8", "replace") if ok else ""

    array = cg.CGWindowListCopyWindowInfo(option, window)
    if not array:
        return []
    try:
        windows = []
        for index in range(cf.CFArrayGetCount(array)):
            entry = cf.CFArrayGetValueAtIndex(array, index)
            rect = _Rect()
            bounds = value(entry, "kCGWindowBounds")
            if bounds:
                cg.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect))
            windows.append({
                "id": number(entry, "kCGWindowNumber"),
                "pid": number(entry, "kCGWindowOwnerPID"),
                "layer": number(entry, "kCGWindowLayer"),
                "app": text(entry, "kCGWindowOwnerName"),
                "titulo": text(entry, "kCGWindowName"),
                "width": rect.size.width,
                "height": rect.size.height,
            })
        return windows
    finally:
        cf.CFRelease(array)


def list_windows() -> list[Source]:
    """Las ventanas a la vista. En un navegador el título es el de la pestaña activa."""
    if sys.platform != "darwin":
        return []
    own = {os.getpid(), os.getppid()}
    return [
        Source("ventana", (w["id"],), w["titulo"].strip() or w["app"], w["app"])
        for w in _window_info(_ON_SCREEN | _NO_DESKTOP)
        if w["layer"] == 0 and w["pid"] not in own
        and w["width"] >= MIN_WINDOW[0] and w["height"] >= MIN_WINDOW[1]
    ][:MAX_WINDOWS]


def grab_window(source: Source, thumb: bool = False) -> Shot:
    """La ventana entera, aunque esté tapada. `SourceGone` si se cerró."""
    if sys.platform != "darwin":
        raise SourceGone("Elegir una ventana sólo funciona en macOS. Elegí un monitor.")
    window = source.valor[0]
    current = next((w for w in _window_info(_INCLUDING, window) if w["id"] == window), None)
    # La app también tiene que coincidir: macOS puede reusar el id de una ventana cerrada.
    if current is None or (source.app and current["app"] != source.app):
        raise SourceGone(f"La ventana «{source.nombre}» ya no está abierta. Elegí otra pantalla o ventana.")

    cg, cf = _mac()
    null = _Rect(_Point(float("inf"), float("inf")), _Size(0, 0))  # CGRectNull: su tamaño
    options = _IGNORE_FRAMING | _OPAQUE | (_NOMINAL if thumb else 0)
    image = cg.CGWindowListCreateImage(null, _INCLUDING, window, options)
    if not image:
        raise SourceGone(f"No se pudo capturar la ventana «{source.nombre}». Elegí otra pantalla o ventana.")
    data = None
    try:
        width, height = cg.CGImageGetWidth(image), cg.CGImageGetHeight(image)
        stride = cg.CGImageGetBytesPerRow(image)
        if cg.CGImageGetBitsPerPixel(image) != 32 or width < 2 or height < 2:
            raise SourceGone(f"No se pudo capturar la ventana «{source.nombre}». Elegí otra pantalla o ventana.")
        data = cg.CGDataProviderCopyData(cg.CGImageGetDataProvider(image))
        if not data:
            raise RuntimeError("macOS no entregó la imagen de la ventana.")
        raw = ctypes.string_at(cf.CFDataGetBytePtr(data), cf.CFDataGetLength(data))
    finally:
        if data:
            cf.CFRelease(data)
        cf.CFRelease(image)
    row = width * 4
    if stride != row:
        raw = b"".join(raw[y * stride:y * stride + row] for y in range(height))
    return (width, height), raw
