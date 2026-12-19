"""Prueba de humo del visor Linux instalado desde el .deb.

    xvfb-run -a python3 scripts/linux-viewer-smoke.py <carpeta sidecar> [<binario de la app>]

Usa sólo lo que trae el bundle (src.ui.lan, src.ui.viewer y websockets) más el python3
del sistema, igual que la app instalada:

1. El sidecar del bundle se empareja con un anfitrión falso por TLS con certificado fijado.
2. La app instalada arranca su sidecar y la ventana local recibe el aviso de que falta
   viewer.json, con la ruta donde copiarlo.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

SIDECAR = Path(sys.argv[1]).resolve()
APP = Path(sys.argv[2]) if len(sys.argv) > 2 else None
sys.path.insert(0, str(SIDECAR))

from websockets.asyncio.client import connect  # noqa: E402
from websockets.asyncio.server import serve  # noqa: E402

from src.ui import lan  # noqa: E402


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def window(port: int, seconds: float = 30):
    """Se conecta como la ventana local, reintentando mientras el sidecar arranca."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while True:
        try:
            return await connect(f"ws://127.0.0.1:{port}")
        except OSError:
            if loop.time() > deadline:
                raise AssertionError(f"nadie escucha en 127.0.0.1:{port}") from None
            await asyncio.sleep(0.2)


async def lan_message(ws, connected: bool) -> dict:
    async with asyncio.timeout(15):
        while True:
            message = json.loads(await ws.recv())
            if message.get("type") == "lan" and message["connected"] is connected and (
                connected or message.get("message")
            ):
                return message


async def sidecar_pairs(work: Path) -> None:
    os.chdir(work)
    host_port, app_port = free_port(), free_port()
    lan.create_pairing("127.0.0.1", host_port)
    shutil.copy("data/lan/pair.json", "data/lan/viewer.json")
    pairing = lan.load_pairing(Path("data/lan/pair.json"))

    async def host(sock) -> None:
        if await sock.recv() == pairing["token"]:
            await sock.send("paired")
            await sock.send(json.dumps({"type": "state", "recording": False}))
            await sock.wait_closed()

    async with serve(host, "127.0.0.1", host_port, **lan.host_options(lan.LAN_DIR)):
        proc = await asyncio.create_subprocess_exec(
            "python3", "-X", "utf8", "-m", "src.ui.viewer", "--port", str(app_port), "--supervised",
            cwd=work, env={**os.environ, "PYTHONPATH": str(SIDECAR)}, stdin=asyncio.subprocess.PIPE,
        )
        try:
            async with await window(app_port) as ws:
                await lan_message(ws, connected=True)
            print("OK sidecar del bundle emparejado con el anfitrión")
        finally:
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), 10)


async def app_starts(work: Path) -> None:
    home = work / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share")}
    env.pop("NUBARA_ROOT", None)
    proc = subprocess.Popen([str(APP)], env=env, cwd="/")
    try:
        async with await window(8775, 60) as ws:
            message = await lan_message(ws, connected=False)
        assert "Falta el enlace LAN" in message["message"], message
        assert "com.nubara-talk.app" in message["message"], message
        print("OK la app arrancó el visor:", message["message"])
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log = next(home.rglob("sidecar.log"), None)
        if log:
            print("--- sidecar.log ---\n" + log.read_text(encoding="utf-8", errors="replace"))


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        await sidecar_pairs(Path(tmp))
    if APP:
        with tempfile.TemporaryDirectory() as tmp:
            await app_starts(Path(tmp))


if __name__ == "__main__":
    asyncio.run(main())
