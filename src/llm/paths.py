"""Dónde buscar los binarios de las CLI.

Arrancada desde el Finder, la app no hereda el PATH del shell sino el de launchd:
`/usr/bin:/bin:/usr/sbin:/sbin` y nada más. `ollama` vive en `/usr/local/bin` y `claude`
en `~/.local/bin`, así que los dos quedan invisibles y la ventana dice que no hay
ninguna CLI instalada aunque estén las dos. Desde una terminal andaba; empaquetada, no.
Ver ADR-043.

Se arregla una vez, al arrancar el sidecar: se le pregunta el PATH al shell de login y se
le suman los lugares donde de hecho se instalan estas herramientas.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading

log = logging.getLogger(__name__)

# Los lugares donde terminan los instaladores de siempre. Se agregan aunque el shell de
# login no conteste: es el piso que hace que la app funcione recién bajada.
EXTRA_DIRS = (
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
    "~/.local/bin",
    "~/.cargo/bin",
    "~/bin",
    "/usr/bin",
    "/bin",
    "/usr/sbin",
    "/sbin",
)

_lock = threading.Lock()
_ready = False


def login_shell_path(timeout: float = 4.0) -> str:
    """El PATH que ve una terminal recién abierta, o vacío si no se pudo averiguar.

    Es la única forma de enterarse de lo que el usuario puso en su `.zshrc`: nvm, pyenv,
    un directorio propio. Con `-l` y no con `-i`: un shell interactivo puede quedarse
    esperando a un prompt y colgar el arranque.
    """
    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        out = subprocess.run(
            [shell, "-lc", 'printf %s "$PATH"'],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("no se pudo leer el PATH de %s: %s", shell, exc)
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def ensure_path() -> str:
    """Completa `PATH` con el del shell de login y los lugares de siempre. Idempotente."""
    global _ready
    with _lock:
        if _ready or os.name == "nt":
            return os.environ.get("PATH", "")

        parts: list[str] = []
        for chunk in (os.environ.get("PATH", ""), login_shell_path()):
            parts.extend(p for p in chunk.split(os.pathsep) if p)
        parts.extend(os.path.expanduser(d) for d in EXTRA_DIRS)

        seen: set[str] = set()
        ordered = [p for p in parts if not (p in seen or seen.add(p))]
        os.environ["PATH"] = os.pathsep.join(ordered)
        _ready = True
        log.debug("PATH resuelto: %s", os.environ["PATH"])
        return os.environ["PATH"]


def which(program: str) -> str | None:
    """`shutil.which`, pero mirando también donde el Finder no dejó mirar."""
    if not program:
        return None
    if os.path.sep in program:
        return program if os.access(program, os.X_OK) else None
    ensure_path()
    return shutil.which(program)
