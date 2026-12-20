"""Enlace LAN opcional: WebSocket cifrado, certificado fijado, lectura y pedidos al LLM."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import ssl
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

LAN_DIR = Path("data/lan")
READ_ONLY = ("sessions", "transcript", "answers", "search")
# Lo único que el visor puede pedirle al anfitrión además de leer: que su LLM conteste
# o resuma. Corre en el anfitrión con sus modelos y la respuesta llega a todas las
# ventanas. Grabar, compartir la pantalla, los modelos y las claves siguen siendo sólo
# del anfitrión. Ver ADR-054.
REMOTE_ACTIONS = ("ask", "resumen")
VIEWER_REQUESTS = READ_ONLY + REMOTE_ACTIONS
SHARED_EVENTS = {
    "state", "segment", "translation", "language", "sessions", "answer_saved", "screen",
    "prompts", "answer_start", "answer_chunk", "answer", "answer_failed",
}
LOCAL_ORIGINS = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost", None]
# Las IPs de Tailscale salen del espacio CGNAT, que Python no cuenta como privado. Sólo se
# alcanzan desde la tailnet, así que valen igual que una IP de la LAN. Ver ADR-050.
TAILSCALE = ipaddress.IPv4Network("100.64.0.0/10")
TAILSCALE_CLI = (
    "tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    r"C:\Program Files\Tailscale\tailscale.exe",
)


def restrict(path: Path) -> None:
    """Deja el archivo o la carpeta legible sólo para el usuario actual.

    En macOS y Linux alcanza con los bits POSIX. En Windows `chmod` no toca la ACL, así que se
    corta la herencia y se le da acceso sólo al usuario con `icacls`.
    """
    if os.name != "nt":
        path.chmod(0o700 if path.is_dir() else 0o600)
        return
    user = os.environ.get("USERNAME")
    if not user:
        raise RuntimeError("No se pudo saber el usuario de Windows para proteger el enlace LAN.")
    try:
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F" if path.is_dir() else f"{user}:F"],
            check=True, capture_output=True, text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"No se pudieron restringir los permisos de {path}.") from exc


def load_pairing(path: Path) -> dict:
    """Lee y valida un archivo de enlace. Cualquier problema sale como ValueError legible."""
    try:
        pairing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"No se pudo leer {path.name}: {exc}") from exc
    if not isinstance(pairing, dict):
        raise ValueError(f"{path.name} no es un archivo de enlace LAN.")
    url, fingerprint, token = (pairing.get(k) for k in ("url", "fingerprint", "token"))
    try:
        address = urlparse(url) if isinstance(url, str) else None
        port = address.port if address else None
    except ValueError:
        address = port = None
    if not address or address.scheme != "wss" or not address.hostname or not port:
        raise ValueError(f"{path.name}: la URL debe ser wss://IP:puerto.")
    if not isinstance(fingerprint, str) or len(fingerprint) != 64 or any(
        c not in "0123456789abcdef" for c in fingerprint
    ):
        raise ValueError(f"{path.name}: la huella del certificado no es válida.")
    if not isinstance(token, str) or len(token) < 32:
        raise ValueError(f"{path.name}: falta el token o es demasiado corto.")
    return {"url": url, "fingerprint": fingerprint, "token": token,
            "host": address.hostname, "port": port}


def host_options(folder: Path) -> dict:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return {
        "ssl": context,
        "origins": [None],
    }


async def mirror(local, pairing: dict) -> None:
    """Sirve de puente para la ventana local y verifica TLS antes de enviar credenciales."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    # Fijamos el certificado de la conexión antes de transmitir el token. La
    # autenticación de la app va dentro de TLS para que un MITM no pueda leerla.
    while True:
        try:
            async with connect(
                pairing["url"], ssl=context, proxy=None, open_timeout=3,
                close_timeout=2, max_size=None,
            ) as remote:
                peer = remote.transport.get_extra_info("ssl_object").getpeercert(binary_form=True)
                if not hmac.compare_digest(hashlib.sha256(peer).hexdigest(), pairing["fingerprint"]):
                    raise ValueError("El certificado LAN no coincide con el archivo de enlace.")
                await remote.send(pairing["token"])
                if await asyncio.wait_for(remote.recv(), 5) != "paired":
                    raise ValueError("El anfitrión rechazó el archivo de enlace.")
                await local.send(json.dumps({"type": "lan", "connected": True}))

                async def forward_requests():
                    async for raw in local:
                        # Un mensaje roto de la ventana se descarta: no puede cortar el
                        # enlace ni hacerse pasar por un error del anfitrión.
                        try:
                            message = json.loads(raw)
                        except (ValueError, UnicodeError):
                            continue
                        if isinstance(message, dict) and message.get("type") in VIEWER_REQUESTS:
                            await remote.send(raw)

                async def forward_events():
                    async for raw in remote:
                        await local.send(raw)

                tasks = [asyncio.create_task(forward_requests()), asyncio.create_task(forward_events())]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        # asyncio.TimeoutError: en Python 3.10 (visor Linux) no es el TimeoutError nativo.
        except (OSError, TimeoutError, asyncio.TimeoutError, ValueError, ConnectionClosed) as exc:
            if local.state is not State.OPEN:
                return
            message = str(exc) if isinstance(exc, ValueError) else "Buscando el anfitrión LAN…"
            await local.send(json.dumps({"type": "lan", "connected": False, "message": message}))
        else:
            if local.state is not State.OPEN:
                return
            await local.send(json.dumps({"type": "lan", "connected": False}))
        await asyncio.sleep(1)


async def serve_viewer(local, pairing: dict | None, problem: str | None = None) -> None:
    """Atiende la ventana local de un equipo visor mientras esté abierta.

    Sin enlace válido (`pairing` None) sólo informa `problem` y espera a que se cierre.
    """
    # Informa el modo antes del primer intento de conexión.
    await local.send(json.dumps({"type": "lan", "connected": False, "message": problem}))
    if pairing is None:
        await local.wait_closed()
        return
    relay = asyncio.create_task(mirror(local, pairing))
    try:
        await local.wait_closed()
    finally:
        relay.cancel()
        await asyncio.gather(relay, return_exceptions=True)


def reachable_only_inside(ip: ipaddress.IPv4Address) -> bool:
    """True si la IP sólo se alcanza desde la LAN o la tailnet, nunca desde internet."""
    if ip.is_unspecified or ip.is_multicast:
        return False
    return ip.is_private or ip in TAILSCALE


def tailscale_ip() -> str:
    """La IPv4 de este equipo en la tailnet, leída con `tailscale ip -4`."""
    for candidate in TAILSCALE_CLI:
        program = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
        if not program:
            continue
        try:
            out = subprocess.run([program, "ip", "-4"], check=True, capture_output=True,
                                 text=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("Tailscale no respondió. ¿Está iniciado y con sesión abierta?") from exc
        for line in out.stdout.split():
            try:
                if ipaddress.IPv4Address(line) in TAILSCALE:
                    return line
            except ValueError:
                continue
        raise RuntimeError("Tailscale no tiene una IPv4 asignada en este equipo.")
    raise RuntimeError("No se encontró Tailscale. Instálalo o pasa la IP a mano.")


def create_pairing(address: str, port: int) -> None:
    ip = ipaddress.IPv4Address(address)
    if not reachable_only_inside(ip):
        raise ValueError("Usa la IPv4 privada o de Tailscale (100.64.0.0/10) del anfitrión.")
    if not 1024 <= port <= 65535 or port == 8775:
        raise ValueError("El puerto LAN debe estar entre 1024 y 65535 y ser distinto de 8775.")

    LAN_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    restrict(LAN_DIR)
    key_path = LAN_DIR / "key.pem"
    cert_path = LAN_DIR / "cert.pem"
    if not key_path.exists() or not cert_path.exists():
        # En macOS y Linux se usa el openssl del sistema. En Windows se busca en PATH.
        try:
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-nodes", "-subj", "/CN=Nubara Talk LAN", "-days", "3650",
                "-keyout", str(key_path), "-out", str(cert_path),
            ], check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise RuntimeError("Instala OpenSSL y agrégalo a PATH en el anfitrión.") from exc
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"No se pudo crear el certificado LAN: {exc.stderr.strip()}") from exc
        restrict(key_path)

    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(
        cert_path.read_text(encoding="ascii")
    )).hexdigest()
    pairing = {
        "url": f"wss://{ip}:{port}",
        "fingerprint": fingerprint,
        "token": secrets.token_urlsafe(32),
    }
    pair_path = LAN_DIR / "pair.json"
    descriptor = os.open(pair_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(pairing, file, indent=2)
    restrict(pair_path)
    print(f"Copia {pair_path} al equipo visor como data/lan/viewer.json. Reinicia ambas apps.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generar el enlace LAN de Nubara Talk")
    parser.add_argument("address", help="IPv4 privada o de Tailscale del anfitrión, o 'tailscale'")
    parser.add_argument("--port", type=int, default=8776)
    args = parser.parse_args()
    try:
        address = tailscale_ip() if args.address.lower() == "tailscale" else args.address
        create_pairing(address, args.port)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
