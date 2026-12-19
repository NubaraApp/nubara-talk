"""Tests unitarios del enlace LAN: archivo de enlace, validación y permisos."""

from __future__ import annotations

import hashlib
import json
import os
import ssl
import stat
import subprocess
from pathlib import Path

import pytest

from src.ui import lan

VALID = {
    "url": "wss://192.168.1.20:8776",
    "fingerprint": "a" * 64,
    "token": "t" * 43,
}


def write(path: Path, data: object) -> Path:
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


# ------------------------------------------------------------------ create_pairing


@pytest.mark.usefixtures("workdir", "needs_openssl")
class TestCreatePairing:
    def test_genera_certificado_y_archivo(self) -> None:
        lan.create_pairing("192.168.1.20", 8776)
        folder = Path("data/lan")
        pairing = lan.load_pairing(folder / "pair.json")

        assert pairing["url"] == "wss://192.168.1.20:8776"
        assert pairing["host"] == "192.168.1.20"
        assert pairing["port"] == 8776
        der = ssl.PEM_cert_to_DER_cert((folder / "cert.pem").read_text(encoding="ascii"))
        assert pairing["fingerprint"] == hashlib.sha256(der).hexdigest()

    @pytest.mark.skipif(os.name == "nt", reason="bits POSIX")
    def test_permisos_solo_del_usuario(self) -> None:
        lan.create_pairing("192.168.1.20", 8776)
        folder = Path("data/lan")
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        assert stat.S_IMODE((folder / "key.pem").stat().st_mode) == 0o600
        assert stat.S_IMODE((folder / "pair.json").stat().st_mode) == 0o600

    def test_regenerar_cambia_token_y_conserva_certificado(self) -> None:
        lan.create_pairing("192.168.1.20", 8776)
        first = lan.load_pairing(Path("data/lan/pair.json"))
        lan.create_pairing("192.168.1.21", 9000)
        second = lan.load_pairing(Path("data/lan/pair.json"))

        assert second["token"] != first["token"]
        assert second["fingerprint"] == first["fingerprint"]
        assert second["url"] == "wss://192.168.1.21:9000"

    def test_acepta_ip_de_tailscale(self) -> None:
        lan.create_pairing("100.101.102.103", 8776)
        pairing = lan.load_pairing(Path("data/lan/pair.json"))
        assert pairing["host"] == "100.101.102.103"

    @pytest.mark.parametrize("address", ["8.8.8.8", "0.0.0.0", "224.0.0.1", "100.63.255.255", "100.128.0.1"])
    def test_rechaza_ip_no_privada(self, address: str) -> None:
        with pytest.raises(ValueError, match="IPv4 privada"):
            lan.create_pairing(address, 8776)
        assert not Path("data/lan").exists()

    def test_rechaza_ipv6(self) -> None:
        with pytest.raises(ValueError):
            lan.create_pairing("fe80::1", 8776)

    @pytest.mark.parametrize("port", [80, 1023, 8775, 65536])
    def test_rechaza_puerto(self, port: int) -> None:
        with pytest.raises(ValueError, match="puerto"):
            lan.create_pairing("192.168.1.20", port)


def test_sin_openssl_da_error_legible(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("openssl")

    monkeypatch.setattr(lan.subprocess, "run", missing)
    monkeypatch.setattr(lan, "restrict", lambda _path: None)
    with pytest.raises(RuntimeError, match="OpenSSL"):
        lan.create_pairing("192.168.1.20", 8776)


# ------------------------------------------------------------------ Tailscale


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("192.168.1.20", True), ("10.0.0.5", True), ("172.16.3.4", True), ("127.0.0.1", True),
        ("100.64.0.1", True), ("100.127.255.254", True),
        ("100.63.255.255", False), ("100.128.0.0", False), ("8.8.8.8", False),
        ("0.0.0.0", False), ("224.0.0.1", False),
    ],
)
def test_reachable_only_inside(address: str, expected: bool) -> None:
    import ipaddress

    assert lan.reachable_only_inside(ipaddress.IPv4Address(address)) is expected


class TestTailscaleIp:
    @staticmethod
    def fake_cli(monkeypatch: pytest.MonkeyPatch, stdout: str = "", error: Exception | None = None) -> list:
        calls: list = []

        def run(cmd, **_kwargs):
            calls.append(cmd)
            if error:
                raise error
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

        monkeypatch.setattr(lan.shutil, "which", lambda name: "/usr/bin/tailscale" if name == "tailscale" else None)
        monkeypatch.setattr(lan.subprocess, "run", run)
        return calls

    def test_lee_la_ip(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = self.fake_cli(monkeypatch, "100.80.1.2\n")
        assert lan.tailscale_ip() == "100.80.1.2"
        assert calls == [["/usr/bin/tailscale", "ip", "-4"]]

    def test_ignora_lo_que_no_es_de_la_tailnet(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fake_cli(monkeypatch, "basura\n192.168.1.4\n100.90.0.7\n")
        assert lan.tailscale_ip() == "100.90.0.7"

    def test_sin_ip_asignada(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fake_cli(monkeypatch, "")
        with pytest.raises(RuntimeError, match="IPv4 asignada"):
            lan.tailscale_ip()

    def test_tailscale_detenido(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fake_cli(monkeypatch, error=subprocess.CalledProcessError(1, "tailscale"))
        with pytest.raises(RuntimeError, match="no respondió"):
            lan.tailscale_ip()

    def test_sin_tailscale(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(lan.shutil, "which", lambda _name: None)
        monkeypatch.setattr(lan, "TAILSCALE_CLI", ("tailscale", "/no/existe/tailscale"))
        with pytest.raises(RuntimeError, match="No se encontró Tailscale"):
            lan.tailscale_ip()


# ------------------------------------------------------------------ load_pairing


class TestLoadPairing:
    def test_archivo_valido(self, tmp_path: Path) -> None:
        pairing = lan.load_pairing(write(tmp_path / "viewer.json", VALID))
        assert pairing == {**VALID, "host": "192.168.1.20", "port": 8776}

    def test_ignora_claves_extra(self, tmp_path: Path) -> None:
        pairing = lan.load_pairing(write(tmp_path / "viewer.json", {**VALID, "otra": 1}))
        assert "otra" not in pairing

    def test_no_existe(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="No se pudo leer viewer.json"):
            lan.load_pairing(tmp_path / "viewer.json")

    def test_json_roto(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="No se pudo leer"):
            lan.load_pairing(write(tmp_path / "viewer.json", "{no es json"))

    def test_no_es_objeto(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="no es un archivo de enlace"):
            lan.load_pairing(write(tmp_path / "viewer.json", [VALID]))

    @pytest.mark.parametrize(
        "url",
        [
            None,
            123,
            "",
            "ws://192.168.1.20:8776",
            "https://192.168.1.20:8776",
            "wss://192.168.1.20",
            "wss://:8776",
            "wss://192.168.1.20:99999",
            "wss://192.168.1.20:puerto",
        ],
    )
    def test_url_invalida(self, tmp_path: Path, url: object) -> None:
        with pytest.raises(ValueError, match="URL"):
            lan.load_pairing(write(tmp_path / "viewer.json", {**VALID, "url": url}))

    @pytest.mark.parametrize("fingerprint", [None, "", "a" * 63, "a" * 65, "A" * 64, "g" * 64])
    def test_huella_invalida(self, tmp_path: Path, fingerprint: object) -> None:
        with pytest.raises(ValueError, match="huella"):
            lan.load_pairing(write(tmp_path / "viewer.json", {**VALID, "fingerprint": fingerprint}))

    @pytest.mark.parametrize("token", [None, "", "corto", 12345])
    def test_token_invalido(self, tmp_path: Path, token: object) -> None:
        with pytest.raises(ValueError, match="token"):
            lan.load_pairing(write(tmp_path / "viewer.json", {**VALID, "token": token}))


# ------------------------------------------------------------------ restrict


@pytest.mark.skipif(os.name == "nt", reason="bits POSIX")
def test_restrict_posix(tmp_path: Path) -> None:
    folder = tmp_path / "lan"
    folder.mkdir(mode=0o755)
    file = write(folder / "pair.json", {})
    file.chmod(0o644)

    lan.restrict(folder)
    lan.restrict(file)

    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(file.stat().st_mode) == 0o600


class TestRestrictWindows:
    """En Windows `chmod` no alcanza: se valida el llamado a icacls sin correrlo."""

    @pytest.fixture
    def calls(self, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        seen: list[list[str]] = []

        def fake_run(args, **_kwargs):
            seen.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")

        monkeypatch.setattr(lan.os, "name", "nt")
        monkeypatch.setenv("USERNAME", "ana")
        monkeypatch.setattr(lan.subprocess, "run", fake_run)
        return seen

    def test_archivo(self, tmp_path: Path, calls: list[list[str]]) -> None:
        file = write(tmp_path / "pair.json", {})
        lan.restrict(file)
        assert calls == [["icacls", str(file), "/inheritance:r", "/grant:r", "ana:F"]]

    def test_carpeta_hereda_a_sus_archivos(self, tmp_path: Path, calls: list[list[str]]) -> None:
        lan.restrict(tmp_path)
        assert calls == [["icacls", str(tmp_path), "/inheritance:r", "/grant:r", "ana:(OI)(CI)F"]]

    def test_sin_usuario(self, tmp_path: Path, calls, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("USERNAME")
        with pytest.raises(RuntimeError, match="usuario"):
            lan.restrict(tmp_path)
        assert calls == []

    def test_icacls_falla(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls) -> None:
        def failing(args, **_kwargs):
            raise subprocess.CalledProcessError(5, args, "", "Acceso denegado")

        monkeypatch.setattr(lan.subprocess, "run", failing)
        with pytest.raises(RuntimeError, match="permisos"):
            lan.restrict(tmp_path)
