"""Captura del audio del sistema en Linux: el monitor de la salida por defecto.

PulseAudio y PipeWire (por pipewire-pulse) exponen junto a cada salida una fuente
"monitor" con lo que suena por ella. `parec` graba de esa fuente sin crear ni cambiar
dispositivos y le pide al servidor de sonido el audio ya en mono a 16 kHz, así que acá no
hay que remuestrear. Es el equivalente del process tap de macOS y del loopback WASAPI de
Windows. Ver ADR-053.

`@DEFAULT_MONITOR@` lo resuelve el servidor al conectar: el monitor de la salida que esté
puesta en ese momento.
"""

from __future__ import annotations

import logging
import queue
import shutil
import subprocess
import threading
import time
from typing import Iterator

import numpy as np

from src.audio.base import TARGET_SR, AudioChunk, AudioSource, Track

log = logging.getLogger(__name__)

BLOCK_MS = 100
_QUEUE_MAX_BLOCKS = 600
DEFAULT_MONITOR = "@DEFAULT_MONITOR@"

MISSING_PAREC = (
    "Falta parec para grabar el audio del sistema. Instálalo con "
    "'sudo apt install pulseaudio-utils' (sirve también con PipeWire)."
)


def parec_command(device: str = DEFAULT_MONITOR) -> list[str]:
    parec = shutil.which("parec")
    if parec is None:
        raise RuntimeError(MISSING_PAREC)
    return [
        parec,
        f"--device={device}",
        "--format=float32le",
        f"--rate={TARGET_SR}",
        "--channels=1",
        f"--latency-msec={BLOCK_MS}",
        "--client-name=Nubara Talk",
        "--stream-name=Audio del sistema",
        "--raw",
    ]


class PulseMonitorSource(AudioSource):
    """Una pista alimentada por `parec` sobre el monitor de la salida activa."""

    def __init__(self, track: Track = "sys", device: str = DEFAULT_MONITOR,
                 command: list[str] | None = None) -> None:
        self._track: Track = track
        self._device = device
        # Inyectable para los tests: cualquier programa que escriba float32 mono a 16 kHz.
        self._command = command
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._queue: queue.Queue[tuple[float, np.ndarray]] = queue.Queue(_QUEUE_MAX_BLOCKS)
        self._lock = threading.Lock()
        self._running = False
        self._ever_started = False
        self.dropped_blocks = 0

    @property
    def track(self) -> Track:
        return self._track

    @property
    def is_running(self) -> bool:
        return self._running

    def open(self) -> None:
        with self._lock:
            if self._proc is not None:
                return
            command = self._command or parec_command(self._device)
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # parec muere enseguida si no hay servidor de sonido o el monitor no existe.
            # Sin esperar un poco, ese error aparecería recién como "pista vacía".
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                self._proc = proc
                log.info("pista %s abierta: %s", self._track, self._device)
                return
            err = (proc.stderr.read() if proc.stderr else b"").decode(errors="replace").strip()
            raise RuntimeError(
                "No se pudo grabar el audio del sistema con parec"
                + (f": {err}" if err else f" (salió con código {proc.returncode}).")
                + " ¿Está corriendo PulseAudio o PipeWire con pipewire-pulse?"
            )

    def start(self) -> None:
        self.open()
        with self._lock:
            if self._running:
                return
            self._running = True
            self._ever_started = True
            self._thread = threading.Thread(target=self._pump, name=f"parec-{self._track}",
                                            daemon=True)
            self._thread.start()

    def _pump(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        nbytes = TARGET_SR * BLOCK_MS // 1000 * 4
        pending = b""
        while self._running:
            data = proc.stdout.read1(nbytes)
            if not data:
                break
            pending += data
            usable = len(pending) - len(pending) % 4
            if usable < nbytes:
                continue
            block, pending = pending[:usable], pending[usable:]
            try:
                self._queue.put_nowait((time.monotonic(), np.frombuffer(block, dtype="<f4").copy()))
            except queue.Full:
                self.dropped_blocks += 1
        if self._running:
            log.warning("parec terminó mientras la pista %s seguía abierta", self._track)
            self._running = False

    def stop(self) -> None:
        with self._lock:
            if self._proc is None:
                return
            self._running = False
            proc, self._proc = self._proc, None
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        if self.dropped_blocks:
            log.warning("parec descartó %d bloques por cola llena", self.dropped_blocks)

    def read(self) -> Iterator[AudioChunk]:
        while True:
            try:
                ts, pcm = self._queue.get(timeout=0.1)
            except queue.Empty:
                if not self._running and self._ever_started:
                    return
                continue
            yield AudioChunk(track=self._track, ts_monotonic=ts, pcm=pcm)
