"""Sidecar mínimo del visor (`src.ui.viewer`), el que usan los builds de Linux."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from src.ui import lan, viewer

ROOT = Path(__file__).resolve().parents[1]
VALID = {"url": "wss://127.0.0.1:9", "fingerprint": "a" * 64, "token": "t" * 43}


def test_no_importa_captura_ni_modelos() -> None:
    # El build de Linux sólo trae websockets: importar torch o numpy lo rompería.
    code = (
        "import sys, src.ui.viewer\n"
        "heavy = {'torch', 'numpy', 'sounddevice', 'silero_vad', 'ctranslate2', 'src.ui.server'}\n"
        "print(sorted(heavy & set(sys.modules)))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True,
                         capture_output=True, text=True)
    assert out.stdout.strip() == "[]"


def test_sin_viewer_json_dice_donde_copiarlo(tmp_path: Path) -> None:
    pairing, problem = viewer.read_viewer(tmp_path / "viewer.json")
    assert pairing is None
    assert str((tmp_path / "viewer.json").resolve()) in problem
    assert "pair.json" in problem


def test_viewer_json_roto_explica(tmp_path: Path) -> None:
    (tmp_path / "viewer.json").write_text("{", encoding="utf-8")
    pairing, problem = viewer.read_viewer(tmp_path / "viewer.json")
    assert pairing is None and "No se pudo leer" in problem


def test_viewer_json_valido(tmp_path: Path) -> None:
    (tmp_path / "viewer.json").write_text(json.dumps(VALID), encoding="utf-8")
    pairing, problem = viewer.read_viewer(tmp_path / "viewer.json")
    assert problem is None and pairing["port"] == 9


def test_ventana_recibe_el_motivo(tmp_path: Path, free_port: int) -> None:
    async def scenario() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(viewer.serve_window(free_port, stop, tmp_path))
        try:
            for _ in range(50):
                try:
                    ws = await connect(f"ws://127.0.0.1:{free_port}")
                    break
                except OSError:
                    await asyncio.sleep(0.05)
            async with ws:
                message = json.loads(await asyncio.wait_for(ws.recv(), 5))
                assert message["type"] == "lan" and message["connected"] is False
                assert "Falta el enlace LAN" in message["message"]
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)

    asyncio.run(scenario())


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("openssl") is None, reason="sin openssl")
def test_proceso_visor_se_empareja_con_un_anfitrion(workdir: Path, free_port: int, app_port: int) -> None:
    """`python -m src.ui.viewer` como proceso aparte, tal como lo arranca la app."""
    lan.create_pairing("127.0.0.1", free_port)
    shutil.copy("data/lan/pair.json", "data/lan/viewer.json")
    pairing = lan.load_pairing(Path("data/lan/pair.json"))

    async def host(socket) -> None:
        if await socket.recv() == pairing["token"]:
            await socket.send("paired")
            await socket.wait_closed()

    async def scenario() -> None:
        from websockets.asyncio.server import serve

        async with serve(host, "127.0.0.1", free_port, **lan.host_options(lan.LAN_DIR)):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "src.ui.viewer", "--port", str(app_port), "--supervised",
                cwd=workdir, env={**os.environ, "PYTHONPATH": str(ROOT)},
                stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                for _ in range(100):
                    try:
                        ws = await connect(f"ws://127.0.0.1:{app_port}")
                        break
                    except OSError:
                        await asyncio.sleep(0.1)
                else:
                    raise AssertionError("el visor no abrió el socket local")
                async with ws:
                    async with asyncio.timeout(10):
                        while True:
                            message = json.loads(await ws.recv())
                            if message.get("type") == "lan" and message["connected"]:
                                break
            finally:
                proc.stdin.close()  # EOF: la app se cerró
                await asyncio.wait_for(proc.wait(), 10)

    asyncio.run(asyncio.wait_for(scenario(), 30))
