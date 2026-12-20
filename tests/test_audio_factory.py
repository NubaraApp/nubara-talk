"""La fuente de audio por plataforma, y la captura de Linux con parec (ADR-053)."""

from __future__ import annotations

import sys

import numpy as np
import pytest

from src.audio import factory, pulse
from src.audio.base import TARGET_SR
from src.audio.devices import is_virtual_input


def test_tap_en_linux_usa_el_monitor_de_pulse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory.sys, "platform", "linux")
    source = factory.make_source("sys", "tap")
    assert isinstance(source, pulse.PulseMonitorSource)
    assert source.track == "sys"


def test_parec_pide_mono_16k_del_monitor_por_defecto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pulse.shutil, "which", lambda _: "/usr/bin/parec")
    command = pulse.parec_command()
    assert command[0] == "/usr/bin/parec"
    assert "--device=@DEFAULT_MONITOR@" in command
    assert f"--rate={TARGET_SR}" in command and "--channels=1" in command
    assert "--format=float32le" in command and "--raw" in command


def test_sin_parec_dice_que_instalar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pulse.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="pulseaudio-utils"):
        pulse.PulseMonitorSource().open()


# Un "parec" de mentira: escribe 0.5 s de una rampa en float32 y se queda vivo.
FAKE_PAREC = (
    "import sys, time, struct\n"
    f"n = {TARGET_SR // 2}\n"
    "sys.stdout.buffer.write(struct.pack(f'<{n}f', *[i / n for i in range(n)]))\n"
    "sys.stdout.buffer.flush()\n"
    "time.sleep(30)\n"
)


def test_entrega_el_audio_de_parec_en_bloques() -> None:
    source = pulse.PulseMonitorSource(command=[sys.executable, "-c", FAKE_PAREC])
    source.start()
    try:
        samples: list[np.ndarray] = []
        for chunk in source.read():
            assert chunk.track == "sys" and chunk.pcm.dtype == np.float32
            samples.append(chunk.pcm)
            if sum(len(s) for s in samples) >= TARGET_SR // 2:
                break
    finally:
        source.stop()
    audio = np.concatenate(samples)
    assert len(audio) == TARGET_SR // 2
    assert audio[0] == 0.0 and audio[-1] == pytest.approx(1.0, abs=1e-3)
    assert not source.is_running


def test_parec_que_muere_al_arrancar_es_un_error_legible() -> None:
    command = [sys.executable, "-c", "import sys; sys.stderr.write('Connection refused'); sys.exit(1)"]
    with pytest.raises(RuntimeError, match="Connection refused"):
        pulse.PulseMonitorSource(command=command).open()


@pytest.mark.parametrize("name", ["Monitor of Built-in Audio Analog Stereo", "Monitor de Audio interno"])
def test_el_monitor_no_cuenta_como_microfono(name: str) -> None:
    assert is_virtual_input(name)
