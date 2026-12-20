"""Puente al LLM.

Reparte según el tipo de modelo: las CLI se invocan por `subprocess` con el prompt por
stdin —sin claves, usando la sesión que el usuario ya tiene abierta, ADR-008— y todo lo
demás va por HTTP, en `providers.py`. Ver ADR-044.

Las CLI siguen primeras en el catálogo por defecto: es el camino que no maneja ninguna
clave. Pero ya no es el único, porque no todos los modelos traen CLI.
"""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.llm import providers
from src.llm.models import CliSpec
from src.llm.paths import ensure_path, which
from src.llm.providers import LlmError, NoModelReady, NotAuthenticated

log = logging.getLogger(__name__)

# Las CLI interactivas escupen spinners y control de cursor aunque stdout no sea un TTY.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\x1b[=>]")

# Señales de que la CLI está instalada pero no autenticada. No es un fallo de red ni un
# bug nuestro: el usuario tiene que ir a loguearse.
_AUTH_HINTS = ("not logged in", "please run /login", "unauthorized", "not authenticated")


# Los errores viven en `providers`, donde también se levantan las llamadas HTTP. Se
# reexportan acá porque este sigue siendo el módulo que todo el resto importa.
__all__ = ["LlmCli", "LlmError", "LlmResponse", "NoModelReady", "NotAuthenticated", "available", "pick"]


@dataclass(frozen=True, slots=True)
class LlmResponse:
    cli_id: str
    text: str
    elapsed: float


def _clean(raw: str) -> str:
    text = _ANSI.sub("", raw)
    # El spinner reescribe la misma línea con \r: queda la última versión de cada una.
    text = "\n".join(line.split("\r")[-1] for line in text.splitlines())
    return text.strip()


def available(spec: CliSpec) -> bool:
    """Si el modelo puede contestar ahora mismo: binario instalado, servidor prendido,
    modelo bajado, clave puesta. Lo decide `providers.status`, que sabe de cada tipo."""
    return providers.ready(spec)


class LlmCli:
    def __init__(self, spec: CliSpec, timeout_s: float = 120.0) -> None:
        self.spec = spec
        self.timeout_s = timeout_s

    def run(
        self,
        prompt: str,
        on_chunk: Callable[[str], None] | None = None,
        images: Sequence[bytes] = (),
    ) -> LlmResponse:
        """Manda el prompt por stdin y devuelve la respuesta limpia.

        Por stdin y no por argv: un fragmento de reunión largo excede el límite de tamaño
        de los argumentos, y pasarlo como argumento obliga a preocuparse por el quoting.
        Nunca con `shell=True`.

        Si se pasa `on_chunk`, se llama con cada trozo nuevo de texto a medida que sale.
        La respuesta completa tarda lo mismo, pero se puede empezar a leer antes.

        `images` son JPEG para un modelo que ve. Una CLI no las puede recibir.
        """
        if images and self.spec.tipo == "cli":
            raise LlmError(f"{self.spec.etiqueta}: una CLI no puede recibir imágenes.")
        if self.spec.tipo != "cli":
            # Todo lo que no es un binario va por HTTP: ollama, cualquier servidor con la
            # API de OpenAI, Anthropic. El streaming se ve igual del lado de la ventana.
            t0 = time.monotonic()
            texto = providers.run(self.spec, prompt, on_chunk, self.timeout_s, images)
            return LlmResponse(
                cli_id=self.spec.id, text=texto, elapsed=time.monotonic() - t0
            )

        ensure_path()
        if which(self.spec.binario) is None:
            raise LlmError(
                f"{self.spec.binario!r} no está instalado o no está en el PATH.\n"
                f"  Elegí o agregá otro modelo en Ajustes ▸ Modelos."
            )

        t0 = time.monotonic()
        proc = subprocess.Popen(
            list(self.spec.command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        # stderr se drena en un hilo: si el proceso lo llena y nadie lee, se traba.
        errors: list[str] = []
        drain = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
        drain.start()

        raw, shown = "", ""
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()

            deadline = t0 + self.timeout_s
            while True:
                piece = proc.stdout.read(64)
                if not piece:
                    break
                raw += piece
                if on_chunk is not None:
                    # Limpiar sobre el acumulado y mandar sólo lo nuevo: una secuencia
                    # ANSI puede quedar partida entre dos lecturas, y limpiar cada trozo
                    # por separado dejaría la mitad de la secuencia en el texto.
                    clean = _clean(raw)
                    if len(clean) > len(shown):
                        on_chunk(clean[len(shown):])
                        shown = clean
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(self.spec.command[0], self.timeout_s)

            proc.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait(timeout=5)
            raise LlmError(
                f"{self.spec.id}: no respondió en {self.timeout_s:.0f} s. "
                f"Subí el tiempo de espera en Ajustes ▸ Modelos, o usá un modelo más chico."
            ) from exc
        finally:
            drain.join(timeout=2)

        elapsed = time.monotonic() - t0
        out = _clean(raw)
        err = _clean("".join(x for x in errors if x))
        blob = f"{out}\n{err}".lower()

        if any(hint in blob for hint in _AUTH_HINTS):
            raise NotAuthenticated(
                f"{self.spec.id}: la CLI está instalada pero no autenticada.\n"
                f"  Logueate en una terminal interactiva y volvé a intentar.\n"
                f"  Dijo: {(err or out).splitlines()[0] if (err or out) else '—'}"
            )

        if proc.returncode != 0:
            raise LlmError(
                f"{self.spec.id}: salió con código {proc.returncode}.\n  {err or out or '—'}"
            )

        if not out:
            raise LlmError(f"{self.spec.id}: respondió vacío. stderr: {err or '—'}")

        return LlmResponse(cli_id=self.spec.id, text=out, elapsed=elapsed)


def pick(candidates: tuple[CliSpec, ...], prefer: str | None = None) -> CliSpec:
    """Elige la primera CLI instalada, o la pedida por id."""
    if prefer is not None:
        for spec in candidates:
            if spec.id == prefer:
                return spec
        known = ", ".join(c.id for c in candidates)
        raise LlmError(f"No hay una CLI con id {prefer!r}. Conocidas: {known}")

    for spec in candidates:
        if available(spec):
            return spec

    # Ninguno está listo: el mensaje dice qué le falta a cada uno, no sólo que fallaron.
    # Antes decía "ninguna CLI está instalada" incluso cuando estaban las dos y lo que
    # faltaba era el PATH, y no había desde dónde arreglarlo. Ver ADR-043.
    detalle = "\n".join(f"  · {c.etiqueta}: {providers.status(c).detalle or 'no está listo'}" for c in candidates)
    raise NoModelReady(
        "Ningún modelo está listo para contestar:\n"
        f"{detalle}\n"
        "Abrí Ajustes ▸ Modelos para bajarlo, prender el servidor o agregar otro."
    )
