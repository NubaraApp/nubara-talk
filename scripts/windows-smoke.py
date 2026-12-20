"""Smoke test driven by the interpreter deployed with the Windows installer."""

import asyncio
import importlib.util
import sys
from pathlib import Path

import ctranslate2
import faster_whisper
import pyaudiowpatch
import sentencepiece
import sounddevice
import torch
import transformers
from silero_vad import load_silero_vad

_spec = importlib.util.spec_from_file_location(
    "smoke_checks", Path(__file__).with_name("smoke_checks.py")
)
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)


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
    asyncio.run(checks.check_sidecar())
    asyncio.run(checks.check_lan(Path(sys.argv[1])))
    print("Packaged audio libraries, Silero, screen capture, desktop sidecar and LAN TLS passed.")
