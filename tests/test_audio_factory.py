"""La fuente de audio por plataforma: Linux falla con un mensaje legible."""

from __future__ import annotations

import pytest

from src.audio import factory


def test_tap_en_linux_explica_que_no_hay_captura(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory.sys, "platform", "linux")
    with pytest.raises(RuntimeError, match="Linux"):
        factory.make_source("sys", "tap")
