"""Sidecar mínimo del equipo visor: sólo puentea la ventana local con el anfitrión.

Es la entrada de los builds que sólo hacen de visor (Linux, ADR-051). No importa nada
de captura, transcripción ni LLM: la única dependencia es `websockets`, así que corre con
el Python del sistema sin torch ni modelos. `src.ui.server` usa la misma lógica cuando
encuentra `viewer.json`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
import threading
from pathlib import Path

from websockets.asyncio.server import serve

from src.ui.lan import LAN_DIR, LOCAL_ORIGINS, load_pairing, serve_viewer

HOST = "127.0.0.1"
PORT = 8775

log = logging.getLogger(__name__)


def read_viewer(path: Path) -> tuple[dict | None, str | None]:
    """El enlace del visor, o por qué no hay. Nunca levanta: la ventana muestra el motivo."""
    if not path.exists():
        return None, (
            f"Falta el enlace LAN. Copia el pair.json del anfitrión a {path.resolve()} "
            "y reinicia la app."
        )
    try:
        return load_pairing(path), None
    except ValueError as exc:
        log.error("Enlace LAN inválido: %s", exc)
        return None, str(exc)


def watch_parent(stop: asyncio.Event, supervised: bool) -> None:
    """El sidecar recibe EOF cuando la app cierra la tubería o termina."""
    if not supervised:
        return
    loop = asyncio.get_running_loop()

    def wait_for_exit() -> None:
        sys.stdin.buffer.read()
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(stop.set)

    threading.Thread(target=wait_for_exit, name="watch-parent", daemon=True).start()


async def serve_window(port: int, stop: asyncio.Event, folder: Path = LAN_DIR) -> None:
    """Atiende la ventana local en 127.0.0.1 hasta que `stop` se active."""
    pairing, problem = read_viewer(folder / "viewer.json")
    async with serve(
        lambda s: serve_viewer(s, pairing, problem), HOST, port, origins=LOCAL_ORIGINS,
    ):
        if pairing:
            log.info("Visor LAN de %s", pairing["url"])
        await stop.wait()


async def main_async(port: int, supervised: bool = False) -> None:
    stop = asyncio.Event()
    watch_parent(stop, supervised)
    await serve_window(port, stop)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Sidecar del visor LAN de nubara-talk")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--supervised", action="store_true")
    args = parser.parse_args()
    try:
        asyncio.run(main_async(args.port, args.supervised))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
