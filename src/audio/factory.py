"""Elección de la fuente de audio.

Existe para que cambiar de BlackHole a captura nativa sea un argumento, no una edición:
fuera de ``src/audio/`` nadie nombra una clase concreta.

La app pide siempre ``"tap"`` para la pista ``sys``: es lo único que captura el audio del
sistema sin crear dispositivos ni cambiar la salida por defecto (ADR-042). BlackHole sigue
alcanzable para los spikes de terminal, que no pueden usar el tap.
"""

from __future__ import annotations

import sys

from src.audio.base import AudioSource, Track

TAP = "tap"


def make_source(track: Track, device: str | int) -> AudioSource:
    """Devuelve la fuente de la pista. `device="tap"` usa el process tap nativo."""
    if isinstance(device, str) and device.strip().lower() == TAP:
        if sys.platform == "win32":
            from src.audio.wasapi import WasapiLoopbackSource

            return WasapiLoopbackSource(track)
        if sys.platform.startswith("linux"):
            # En Linux el equipo sirve como visor del enlace LAN, que no captura nada.
            raise RuntimeError(
                "La captura del audio del sistema todavía no está disponible en Linux. "
                "Usa este equipo como visor LAN de un anfitrión macOS o Windows."
            )

        from src.audio.swift_tap import SwiftTapSource

        return SwiftTapSource(track)

    from src.audio.blackhole import BlackHoleSource

    return BlackHoleSource(track, device)
