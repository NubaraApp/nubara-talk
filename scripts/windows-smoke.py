"""Smoke test driven by the interpreter deployed with the Windows installer."""

import asyncio
import hashlib
import json
import ssl
import sys
import time
from pathlib import Path

import ctranslate2
import faster_whisper
import pyaudiowpatch
import sentencepiece
import sounddevice
import torch
import transformers
from silero_vad import load_silero_vad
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


if __name__ == "__main__":
    # Import the binary dependencies and run the VAD model shipped with Silero.
    assert pyaudiowpatch.paWASAPI
    assert faster_whisper.WhisperModel and ctranslate2.get_supported_compute_types("cpu")
    assert sentencepiece.SentencePieceProcessor and transformers.AutoTokenizer
    assert sounddevice.InputStream
    with torch.inference_mode():
        assert load_silero_vad(onnx=True)(torch.zeros(512), 16000).numel() == 1
    # Screen sharing (ADR-052): grab the primary monitor and encode it as JPEG.
    from src.screen.capture import encode
    import mss

    with mss.MSS() as screen:
        shot = screen.grab(screen.monitors[1])
    assert encode(shot.size, shot.bgra)[0][:2] == b"\xff\xd8"
    asyncio.run(check_sidecar())
    asyncio.run(check_lan(Path(sys.argv[1])))
    print("Packaged audio libraries, Silero, screen capture, desktop sidecar and LAN TLS passed.")
