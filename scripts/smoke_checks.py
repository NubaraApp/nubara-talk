"""Sidecar and LAN probes shared by the Windows and Linux smoke tests.

Loaded by path (the embedded Windows Python does not put the script folder on sys.path).
"""

import asyncio
import hashlib
import json
import ssl
import time
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed


async def check_sidecar() -> None:
    deadline = time.monotonic() + 45
    while True:
        try:
            socket = await connect(
                "ws://127.0.0.1:8775", origin="http://tauri.localhost",
                proxy=None, open_timeout=2,
            )
            break
        except (OSError, TimeoutError):
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(1)

    async with socket:
        prompts = json.loads(await asyncio.wait_for(socket.recv(), timeout=15))
        assert prompts["type"] == "prompts" and prompts["templates"]
        state = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
        assert state["type"] == "state" and state["running"] is False
        await socket.send('{"type":"sessions"}')
        sessions = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
        assert sessions == {"type": "sessions", "rows": []}


async def check_lan(pairing_file: Path) -> None:
    pairing = json.loads(pairing_file.read_text(encoding="utf-8"))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname = False
    tls.verify_mode = ssl.CERT_NONE

    async with connect(pairing["url"], ssl=tls, proxy=None) as socket:
        peer = socket.transport.get_extra_info("ssl_object").getpeercert(binary_form=True)
        assert hashlib.sha256(peer).hexdigest() == pairing["fingerprint"]
        await socket.send(pairing["token"])
        assert await asyncio.wait_for(socket.recv(), timeout=5) == "paired"
        # The viewer gets the prompt catalog first, to build its answer buttons (ADR-054).
        prompts = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
        assert prompts["type"] == "prompts" and prompts["templates"]
        assert json.loads(await asyncio.wait_for(socket.recv(), timeout=5))["type"] == "state"
        await socket.send('{"type":"sessions"}')
        assert json.loads(await asyncio.wait_for(socket.recv(), timeout=5))["type"] == "sessions"
        await socket.send('{"type":"stop"}')
        try:
            await asyncio.wait_for(socket.recv(), timeout=5)
        except ConnectionClosed as error:
            assert error.rcvd and error.rcvd.code == 1008
        else:
            raise AssertionError("The LAN viewer could send a capture command.")
