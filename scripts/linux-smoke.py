"""Smoke test driven by the interpreter shipped in the Linux .deb (ADR-053).

Run with the bundled Python, under xvfb-run and with a PulseAudio null sink as the
default output:  python3 scripts/linux-smoke.py <pair.json>
Without arguments it only checks the engine (libraries, Silero, screen, system audio).
"""

import asyncio
import importlib.util
import math
import struct
import subprocess
import sys
import time
from pathlib import Path

import ctranslate2
import faster_whisper
import numpy as np
import sentencepiece
import sounddevice
import torch
import transformers
from silero_vad import load_silero_vad

# The sidecar and LAN probes are the same as on Windows.
_spec = importlib.util.spec_from_file_location(
    "smoke_checks", Path(__file__).with_name("smoke_checks.py")
)
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)


def check_system_audio() -> None:
    """Play a 440 Hz tone on the default output and hear it through the monitor."""
    from src.audio.factory import make_source

    rate = 16_000
    tone = struct.pack(f"<{rate * 3}f", *(0.5 * math.sin(2 * math.pi * 440 * i / rate)
                                         for i in range(rate * 3)))
    source = make_source("sys", "tap")
    source.start()
    player = subprocess.Popen(
        ["pacat", "--playback", "--format=float32le", f"--rate={rate}", "--channels=1", "--raw"],
        stdin=subprocess.PIPE,
    )
    player.stdin.write(tone)
    player.stdin.close()
    heard: list[np.ndarray] = []
    deadline = time.monotonic() + 10
    try:
        for chunk in source.read():
            heard.append(chunk.pcm)
            if max(float(np.abs(c).max()) for c in heard) > 0.2 or time.monotonic() > deadline:
                break
    finally:
        source.stop()
        player.wait(timeout=10)
    peak = max(float(np.abs(c).max()) for c in heard)
    assert peak > 0.2, f"the monitor of the default output stayed silent (peak {peak:.3f})"


def check_engine() -> None:
    assert faster_whisper.WhisperModel and ctranslate2.get_supported_compute_types("cpu")
    assert sentencepiece.SentencePieceProcessor and transformers.AutoTokenizer
    assert sounddevice.query_devices() is not None
    with torch.inference_mode():
        assert load_silero_vad(onnx=True)(torch.zeros(512), 16000).numel() == 1

    from src.screen.capture import encode, screen_blocker
    import mss

    assert screen_blocker() is None
    with mss.MSS() as screen:
        shot = screen.grab(screen.monitors[1])
    assert encode(shot.size, shot.bgra)[0][:2] == b"\xff\xd8"
    check_system_audio()


if __name__ == "__main__":
    check_engine()
    if len(sys.argv) > 1:
        asyncio.run(checks.check_sidecar())
        asyncio.run(checks.check_lan(Path(sys.argv[1])))
        print("Packaged engine, system audio, screen capture, desktop sidecar and LAN TLS passed.")
    else:
        print("Packaged engine, system audio and screen capture passed.")
