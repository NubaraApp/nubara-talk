"""El catálogo de modelos: qué puede contestar y cómo se lo alcanza.

Hasta acá el único camino era una CLI ya instalada y autenticada (ADR-008): sin claves en
el repo y sin API. Sigue siendo el camino por defecto y el primero de la lista, pero no
alcanzaba: hay modelos locales que no traen CLI —LM Studio, llama.cpp, vLLM— y
proveedores a los que sólo se llega por HTTP. Un modelo es ahora un `tipo` más cómo
alcanzarlo. Ver ADR-044.

El catálogo vive en `config/modelos.yaml`, que escribe la app. No en `config/prompts.yaml`:
ese archivo está lleno de comentarios que explican por qué cada cosa está donde está, y
reescribirlo desde la ventana los borraría. La primera vez se migra solo lo que haya en
`cli.candidatos`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

log = logging.getLogger(__name__)

DEFAULT_PATH = Path("config/modelos.yaml")

# Cómo se le habla a un modelo:
#   cli        — un binario por subprocess, con el prompt por stdin. Sin claves.
#   ollama     — el demonio de ollama, por su propia API. Es el que sabe bajar modelos.
#   openai     — cualquier servidor con la API de OpenAI: LM Studio, llama.cpp, vLLM,
#                OpenAI, Groq, OpenRouter, DeepSeek, Together…
#   anthropic  — la API de mensajes de Anthropic.
TIPOS = ("cli", "ollama", "openai", "anthropic")

BASE_POR_DEFECTO = {
    "ollama": "http://127.0.0.1:11434",
    "anthropic": "https://api.anthropic.com",
}

_LOOPBACK = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "[::1]"}


@dataclass(frozen=True, slots=True)
class CliSpec:
    """Un modelo del catálogo. Se sigue llamando así porque empezó siendo sólo CLI."""

    id: str
    tipo: str = "cli"
    # Cómo se lo nombra en la ventana. Sin esto se muestra el id, que suele alcanzar.
    nombre: str = ""
    # tipo cli: el binario y sus argumentos.
    command: tuple[str, ...] = ()
    # tipo ollama/openai/anthropic: el nombre del modelo del lado del proveedor.
    modelo: str = ""
    base_url: str = ""
    # Variable de entorno donde buscar la clave, antes que en el archivo local.
    api_key_env: str = ""
    # Si el texto no sale de la máquina. Se calcula solo cuando no se declara.
    local: bool = False
    # Lo que cambia según el motor: `think`, `keep_alive`, `temperature`, `num_ctx`…
    opciones: dict[str, Any] = field(default_factory=dict)

    @property
    def etiqueta(self) -> str:
        return self.nombre or self.id

    @property
    def binario(self) -> str:
        return self.command[0] if self.command else ""

    @property
    def base(self) -> str:
        return (self.base_url or BASE_POR_DEFECTO.get(self.tipo, "")).rstrip("/")

    @property
    def necesita_clave(self) -> bool:
        """Si sin clave no hay llamada. Un servidor local suele no pedir ninguna."""
        return self.tipo in ("openai", "anthropic") and not self.local


def es_local(tipo: str, base_url: str) -> bool:
    if tipo == "cli":
        return False  # depende de qué CLI sea; se declara a mano
    if tipo == "ollama":
        host = urlparse(base_url or BASE_POR_DEFECTO["ollama"]).hostname or ""
        return host in _LOOPBACK
    host = urlparse(base_url).hostname or ""
    return host in _LOOPBACK


def parse(entry: dict[str, Any]) -> CliSpec:
    """Un renglón del YAML a `CliSpec`, con lo viejo y lo nuevo."""
    if "id" not in entry:
        raise RuntimeError(f"A un modelo le falta el id: {entry!r}")

    tipo = str(entry.get("tipo") or ("cli" if entry.get("comando") else "cli")).strip()
    if tipo not in TIPOS:
        raise RuntimeError(f"El modelo {entry['id']!r} tiene tipo={tipo!r}. Sólo valen {list(TIPOS)}.")

    comando = tuple(str(x) for x in (entry.get("comando") or entry.get("command") or []))
    base_url = str(entry.get("base_url") or entry.get("url") or "").strip()
    modelo = str(entry.get("modelo") or entry.get("model") or "").strip()

    if tipo == "cli" and not comando:
        raise RuntimeError(f"El modelo {entry['id']!r} es de tipo cli y no tiene `comando`.")
    if tipo != "cli" and not modelo:
        raise RuntimeError(f"El modelo {entry['id']!r} necesita `modelo`: cuál pedirle al servidor.")
    if tipo == "openai" and not base_url:
        raise RuntimeError(
            f"El modelo {entry['id']!r} necesita `base_url`, la dirección de la API "
            f"compatible con OpenAI (ej. http://127.0.0.1:1234/v1)."
        )

    declarado = entry.get("local")
    local = bool(declarado) if declarado is not None else es_local(tipo, base_url)

    return CliSpec(
        id=str(entry["id"]),
        tipo=tipo,
        nombre=str(entry.get("nombre") or "").strip(),
        command=comando,
        modelo=modelo,
        base_url=base_url,
        api_key_env=str(entry.get("api_key_env") or "").strip(),
        local=local,
        opciones=dict(entry.get("opciones") or {}),
    )


def dump(spec: CliSpec) -> dict[str, Any]:
    """`CliSpec` a un renglón de YAML, sin los campos que no aplican a su tipo."""
    out: dict[str, Any] = {"id": spec.id, "tipo": spec.tipo}
    if spec.nombre:
        out["nombre"] = spec.nombre
    if spec.tipo == "cli":
        out["comando"] = list(spec.command)
    else:
        out["modelo"] = spec.modelo
        if spec.base_url:
            out["base_url"] = spec.base_url
    if spec.api_key_env:
        out["api_key_env"] = spec.api_key_env
    out["local"] = spec.local
    if spec.opciones:
        out["opciones"] = dict(spec.opciones)
    return out


def parse_all(entries: list[dict[str, Any]]) -> tuple[CliSpec, ...]:
    specs = tuple(parse(e) for e in entries or [])
    vistos: set[str] = set()
    for spec in specs:
        if spec.id in vistos:
            raise RuntimeError(f"Hay dos modelos con el id {spec.id!r}. Los ids no se repiten.")
        vistos.add(spec.id)
    return specs


def load_catalog(path: Path | str = DEFAULT_PATH) -> tuple[tuple[CliSpec, ...], float] | None:
    """El catálogo del archivo propio, o `None` si todavía no existe."""
    path = Path(path)
    if not path.exists():
        return None
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    specs = parse_all(raw.get("modelos") or [])
    return specs, float(raw.get("timeout_s", 120))


def migrar_ollama(spec: CliSpec) -> CliSpec:
    """`ollama run gemma4 --think=false …` pasa a ser un modelo de tipo `ollama`.

    Es el mismo modelo y el mismo demonio, pero por su propia API en vez de por el
    binario: así la app puede decir si está bajado, bajarlo y dejarlo caliente en
    memoria, que por CLI no se puede sin salir a la terminal. Los argumentos que sólo
    existen para que la salida se vea bien en una terminal —`--hidethinking`,
    `--nowordwrap`— no tienen sentido por HTTP y se caen.
    """
    if spec.tipo != "cli" or spec.binario != "ollama" or len(spec.command) < 3:
        return spec
    if spec.command[1] != "run":
        return spec

    modelo = spec.command[2]
    opciones: dict[str, Any] = {}
    args = list(spec.command[3:])
    while args:
        arg = args.pop(0)
        if arg.startswith("--think"):
            valor = arg.split("=", 1)[1] if "=" in arg else (args.pop(0) if args else "true")
            opciones["think"] = str(valor).lower() not in ("false", "0", "no")
        elif arg.startswith(("--keepalive", "--keep-alive")):
            opciones["keep_alive"] = arg.split("=", 1)[1] if "=" in arg else (args.pop(0) if args else "30m")

    return CliSpec(
        id=spec.id,
        tipo="ollama",
        nombre=spec.nombre,
        modelo=modelo,
        base_url=BASE_POR_DEFECTO["ollama"],
        local=True,
        opciones=opciones,
    )


CABECERA = """\
# Los modelos que pueden contestar, en orden. Se usa el primero que esté listo.
#
# Lo escribe la ventana, desde Ajustes ▸ Modelos: si lo editás a mano, los comentarios
# que agregues se pierden en el próximo guardado. Las claves de API no van acá: viven en
# ~/.config/nubara-talk/claves.json, fuera del repo. Ver ADR-044.
#
# PRIVACIDAD: con un modelo `local: true` el texto de la reunión no sale de la máquina.
# Con uno remoto, viaja al proveedor. Si las reuniones son sensibles, dejá uno local
# primero en la lista.
"""


def save_catalog(
    specs: tuple[CliSpec, ...] | list[CliSpec],
    timeout_s: float = 120,
    path: Path | str = DEFAULT_PATH,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cuerpo = yaml.safe_dump(
        {
            "version": 1,
            "timeout_s": float(timeout_s),
            "modelos": [dump(s) for s in specs],
        },
        allow_unicode=True,
        sort_keys=False,
    )
    tmp = path.with_suffix(".tmp")
    tmp.write_text(f"{CABECERA}\n{cuerpo}", encoding="utf-8")
    tmp.replace(path)


# ------------------------------------------------------------------ lo que ofrece la UI

# Cada preajuste es un formulario ya llenado: el usuario elige de dónde sale el modelo y
# sólo tiene que escribir cuál. Los locales no piden clave; los remotos dicen en qué
# variable de entorno buscarla antes de pedirla.
PRESETS = [
    {
        "id": "ollama",
        "nombre": "Ollama (local)",
        "tipo": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "modelo": "gemma3",
        "local": True,
        "ayuda": "El modelo se baja y corre en esta máquina. La app puede bajarlo por vos.",
    },
    {
        "id": "lmstudio",
        "nombre": "LM Studio (local)",
        "tipo": "openai",
        "base_url": "http://127.0.0.1:1234/v1",
        "modelo": "",
        "local": True,
        "ayuda": "Abrí LM Studio y prendé su servidor local. El nombre del modelo es el que muestra ahí.",
    },
    {
        "id": "llamacpp",
        "nombre": "llama.cpp / vLLM (local)",
        "tipo": "openai",
        "base_url": "http://127.0.0.1:8080/v1",
        "modelo": "",
        "local": True,
        "ayuda": "Cualquier servidor con la API de OpenAI. Cambiá el puerto si hace falta.",
    },
    {
        "id": "openai",
        "nombre": "OpenAI",
        "tipo": "openai",
        "base_url": "https://api.openai.com/v1",
        "modelo": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
        "local": False,
    },
    {
        "id": "anthropic",
        "nombre": "Anthropic",
        "tipo": "anthropic",
        "base_url": "https://api.anthropic.com",
        "modelo": "claude-sonnet-4-5",
        "api_key_env": "ANTHROPIC_API_KEY",
        "local": False,
    },
    {
        "id": "groq",
        "nombre": "Groq",
        "tipo": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "modelo": "llama-3.3-70b-versatile",
        "api_key_env": "GROQ_API_KEY",
        "local": False,
    },
    {
        "id": "openrouter",
        "nombre": "OpenRouter",
        "tipo": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "modelo": "anthropic/claude-sonnet-4.5",
        "api_key_env": "OPENROUTER_API_KEY",
        "local": False,
    },
    {
        "id": "deepseek",
        "nombre": "DeepSeek",
        "tipo": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "modelo": "deepseek-chat",
        "api_key_env": "DEEPSEEK_API_KEY",
        "local": False,
    },
    {
        "id": "mistral",
        "nombre": "Mistral",
        "tipo": "openai",
        "base_url": "https://api.mistral.ai/v1",
        "modelo": "mistral-large-latest",
        "api_key_env": "MISTRAL_API_KEY",
        "local": False,
    },
    {
        "id": "cli",
        "nombre": "Una CLI que ya tengas",
        "tipo": "cli",
        "comando": ["claude", "-p"],
        "local": False,
        "ayuda": "Se invoca por subprocess con el prompt por stdin. Usa la sesión que ya tenés abierta: sin claves.",
    },
]
