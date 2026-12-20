"""Elección de dispositivos: el que el sistema ya tiene puesto, nunca uno nuevo.

La app no crea ni cambia dispositivos de audio — ni Multi-Output ni agregados visibles
en Ajustes de Sonido. Para el micrófono lee la entrada por defecto del sistema; para el
audio del sistema usa el process tap nativo, que se cuelga de la salida activa sin
tocarla. Ver ADR-016.

La entrada por defecto puede ser un loopback (BlackHole, Loopback, Soundflower) o un
agregado: eso no es el micrófono, es el audio del sistema volviendo a entrar, y grabarlo
como pista `mic` duplica todo. Cuando pasa se saltea y se usa el primer micrófono real.
"""

from __future__ import annotations

import unicodedata
from typing import Any

import sounddevice as sd

# Nombres que delatan una entrada que no es un micrófono: drivers de loopback y
# dispositivos agregados. Se comparan sobre el nombre plegado (ver `fold`).
_VIRTUAL_HINTS = (
    "blackhole",
    "soundflower",
    "loopback",
    "vb-cable",
    "vb cable",
    "existential",
    "multi-output",
    "multi output",
    "multiple output",
    "salida multiple",
    "multi-salida",
    "aggregate",
    "agregado",
    "nubara",
    "granola",
    # Linux: los monitores de PulseAudio/PipeWire son el audio del sistema, no un micrófono.
    "monitor of",
    "monitor de",
)


def fold(text: str) -> str:
    """Minúsculas y sin acentos, para comparar nombres de dispositivo.

    macOS en español los nombra `Micrófono de MacBook Pro`. Sin esto habría que escribir
    la tilde a mano en la línea de comandos.
    """
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def list_input_devices() -> list[dict[str, Any]]:
    return [d for d in sd.query_devices() if d["max_input_channels"] > 0]


def is_virtual_input(name: str) -> bool:
    """True si el nombre parece un loopback o un agregado, no un micrófono real."""
    folded = fold(name)
    return any(hint in folded for hint in _VIRTUAL_HINTS)


def find_device(substr: str) -> int:
    """Índice del dispositivo de **entrada** cuyo nombre contiene ``substr``.

    Levanta RuntimeError con un mensaje accionable si no hay match o si hay varios.
    """
    needle = fold(substr)
    devices = list_input_devices()
    matches = [d for d in devices if needle in fold(d["name"])]

    if len(matches) == 1:
        return int(matches[0]["index"])

    available = "\n".join(
        f"    [{d['index']}] {d['name']}  ({d['max_input_channels']} ch)" for d in devices
    )

    if not matches:
        hint = ""
        if "blackhole" in needle:
            hint = (
                "\n  BlackHole no aparece como entrada. Revisá:\n"
                "    brew install --cask blackhole-2ch\n"
                "    sudo killall coreaudiod      # o reiniciá la Mac\n"
                "  Si tampoco así, puede faltar el permiso de micrófono para tu terminal:\n"
                "  Configuración del Sistema > Privacidad y seguridad > Micrófono."
            )
        raise RuntimeError(
            f"No hay ningún dispositivo de entrada que contenga {substr!r}.{hint}\n"
            f"  Entradas disponibles:\n{available}"
        )

    names = ", ".join(repr(d["name"]) for d in matches)
    raise RuntimeError(
        f"{substr!r} matchea varios dispositivos de entrada: {names}.\n"
        f"  Usá una subcadena más específica.\n"
        f"  Entradas disponibles:\n{available}"
    )


def default_input_device() -> tuple[int, str | None]:
    """Micrófono a usar sin que el usuario elija nada: el que el sistema ya tiene.

    Devuelve ``(índice, aviso)``. El aviso no es None cuando la entrada por defecto era
    virtual y hubo que saltearla: conviene decirlo, porque si no la pista `mic` graba
    otra cosa de la que el usuario espera y no hay forma de darse cuenta.
    """
    inputs = list_input_devices()
    if not inputs:
        raise RuntimeError(
            "No hay ningún dispositivo de entrada. Revisá Ajustes del Sistema > Sonido."
        )

    raw_default = sd.default.device[0]
    default_index = int(raw_default) if isinstance(raw_default, int) else -1
    default = next((d for d in inputs if int(d["index"]) == default_index), None)

    if default is not None and not is_virtual_input(str(default["name"])):
        return int(default["index"]), None

    real = next((d for d in inputs if not is_virtual_input(str(d["name"]))), None)
    if real is None:
        available = ", ".join(repr(str(d["name"])) for d in inputs)
        raise RuntimeError(
            "Todas las entradas del sistema son dispositivos virtuales o agregados "
            f"({available}). Conectá un micrófono o elegí uno en Ajustes del Sistema > Sonido."
        )

    if default is None:
        return int(real["index"]), (
            f"El sistema no tiene entrada por defecto. Uso {real['name']!r}."
        )

    return int(real["index"]), (
        f"La entrada por defecto del sistema es {default['name']!r}, que es un dispositivo "
        f"virtual y no un micrófono. Uso {real['name']!r}. Si querés otro, cambialo en "
        "Ajustes del Sistema > Sonido > Entrada."
    )
