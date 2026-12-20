"""Elección de la fuente de audio.

Existe para que cambiar de BlackHole a captura nativa sea un argumento, no una edición:
fuera de ``src/audio/`` nadie nombra una clase concreta.

La app pide siempre ``"tap"`` para la pista ``sys``: es lo único que captura el audio del
sistema sin crear dispositivos ni cambiar la salida por defecto (ADR-042). BlackHole sigue
alcanzable para los spikes de terminal, que no pueden usar el tap. En Windows el "tap" es
el loopback WASAPI y en Linux el monitor de PulseAudio/PipeWire (ADR-053).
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
            from src.audio.pulse import PulseMonitorSource

            return PulseMonitorSource(track)

        from src.audio.swift_tap import SwiftTapSource

        return SwiftTapSource(track)

    from src.audio.blackhole import BlackHoleSource

    return BlackHoleSource(track, device)
