"""Fixtures compartidas.

Todo lo de la app usa rutas relativas (`data/lan`, `config/prompts.yaml`), así que cada
test corre con el directorio de trabajo en una carpeta temporal y nunca toca `data/`
del repo.
"""

from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    config.mkdir()
    for name in ("prompts.yaml", "modelos.yaml"):
        source = REPO / "config" / name
        if source.exists():
            shutil.copy(source, config / name)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def pick_port(exclude: int | None = None) -> int:
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port != exclude:
            return port


@pytest.fixture
def free_port() -> int:
    """Puerto libre para el socket LAN del anfitrión."""
    return pick_port()


@pytest.fixture
def app_port(free_port: int) -> int:
    """Otro puerto libre, para el socket local de la ventana."""
    return pick_port(exclude=free_port)


@pytest.fixture
def needs_openssl() -> None:
    if shutil.which("openssl") is None:
        pytest.skip("openssl no está en PATH")
