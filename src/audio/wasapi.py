"""Captura de la salida predeterminada de Windows mediante WASAPI loopback."""

from __future__ import annotations

import logging
import queue
import time
from typing import Iterator

import numpy as np
import pyaudiowpatch as pyaudio
import soxr

from src.audio.base import TARGET_SR, AudioChunk, AudioSource, Track

log = logging.getLogger(__name__)


class WasapiLoopbackSource(AudioSource):
    def __init__(self, track: Track) -> None:
        self._track = track
        self._audio = None
        self._stream = None
        self._running = False
        self._queue: queue.Queue[AudioChunk] = queue.Queue(maxsize=600)
        self._dropped = 0

    @property
    def track(self) -> Track:
        return self._track

    @property
    def is_running(self) -> bool:
        return self._running

    def open(self) -> None:
        if self._stream is not None:
            return
        audio = pyaudio.PyAudio()
        try:
            device = audio.get_default_wasapi_loopback()
            channels = int(device["maxInputChannels"])
            rate = int(device["defaultSampleRate"])
            resampler = soxr.ResampleStream(rate, TARGET_SR, 1, dtype="float32", quality="HQ")

            def callback(data, _frames, _clock, _flags):
                samples = np.frombuffer(data, dtype=np.int16).reshape(-1, channels)
                mono = samples.mean(axis=1, dtype=np.float32) / np.float32(32768)
                self._enqueue(resampler.resample_chunk(mono))
                return None, pyaudio.paContinue

            self._stream = audio.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=int(device["index"]),
                frames_per_buffer=rate // 10,
                stream_callback=callback,
                start=False,
            )
        except BaseException:
            audio.terminate()
            raise
        self._audio = audio
        self._resampler = resampler

    def _enqueue(self, pcm: np.ndarray) -> None:
        if pcm.size:
            try:
                self._queue.put_nowait(AudioChunk(self.track, time.monotonic(), pcm))
            except queue.Full:
                self._dropped += 1

    def start(self) -> None:
        if not self._running:
            self.open()
            self._stream.start_stream()
            self._running = True

    def stop(self) -> None:
        if self._stream is None:
            return
        try:
            self._stream.close()
            self._enqueue(self._resampler.resample_chunk(np.empty(0, dtype=np.float32), last=True))
        finally:
            self._running = False
            self._stream = None
            self._audio.terminate()
            self._audio = None
        if self._dropped:
            log.warning("WASAPI descartó %d bloques por cola llena", self._dropped)

    def read(self) -> Iterator[AudioChunk]:
        while self._running or not self._queue.empty():
            try:
                yield self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
