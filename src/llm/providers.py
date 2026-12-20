"""Cómo se le habla a cada tipo de modelo, y cómo se sabe si está listo antes de llamarlo.

Acá vive todo lo que no es una CLI: el demonio de ollama, cualquier servidor con la API
de OpenAI —LM Studio, llama.cpp, vLLM— y la API de Anthropic. Las CLI siguen en
`bridge.py`, que es quien reparte según el tipo. Ver ADR-044.

Por `urllib` y no por `requests`: es una llamada JSON con streaming, y no vale sumar una
dependencia a un proyecto que ya arrastra torch por otro lado.
"""

from __future__ import annotations

import base64
import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from src.llm import keys
from src.llm.models import CliSpec
from src.llm.paths import which

log = logging.getLogger(__name__)

# Cuánto se espera a que el servidor conteste que existe. Es un chequeo de estado, no una
# generación: si no contesta en dos segundos, está apagado.
SONDEO_S = 2.0


class LlmError(RuntimeError):
    """Cualquier fallo hablando con un modelo. `code` es lo que mira la ventana."""

    code = "llm"


class NotAuthenticated(LlmError):
    code = "sin_clave"


class NoModelReady(LlmError):
    """Ningún modelo del catálogo está en condiciones de contestar."""

    code = "sin_modelo"


# Los estados que puede tener un modelo. La ventana pinta uno distinto para cada uno y
# ofrece la acción que corresponde: bajar el modelo, prender el servidor, pegar la clave.
LISTO = "listo"
FALTA_BINARIO = "falta_binario"
SERVIDOR_CAIDO = "servidor_caido"
FALTA_MODELO = "falta_modelo"
SIN_CLAVE = "sin_clave"
ERROR = "error"


@dataclass(frozen=True, slots=True)
class Estado:
    estado: str
    detalle: str = ""
    # Lo que se puede hacer desde la ventana para arreglarlo: "bajar", "clave", "instalar".
    accion: str = ""
    # Para ollama: si el modelo está además cargado en memoria y la primera respuesta
    # no va a pagar la carga.
    cargado: bool = False

    @property
    def ok(self) -> bool:
        return self.estado == LISTO


# ---------------------------------------------------------------------- HTTP

def _request(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    method: str = "",
):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method or ("POST" if data else "GET"),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 — url del catálogo


def _http_error(exc: Exception, spec: CliSpec) -> LlmError:
    """Traduce el fallo de red a algo que se pueda leer sin abrir la consola."""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            cuerpo = exc.read().decode(errors="replace")[:400]
        except Exception:  # noqa: BLE001 — el cuerpo es de más; el código ya dice bastante
            cuerpo = ""
        detalle = _mensaje_de_error(cuerpo) or cuerpo or exc.reason
        if exc.code in (401, 403):
            return NotAuthenticated(
                f"{spec.etiqueta}: la clave de API no sirve o falta ({exc.code}). {detalle}"
            )
        if exc.code == 404:
            return LlmError(
                f"{spec.etiqueta}: el servidor no conoce el modelo {spec.modelo!r} "
                f"o la dirección {spec.base} está mal. {detalle}"
            )
        if exc.code == 429:
            return LlmError(f"{spec.etiqueta}: el proveedor pidió esperar (429). {detalle}")
        return LlmError(f"{spec.etiqueta}: el servidor contestó {exc.code}. {detalle}")
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, socket.timeout):
        return LlmError(f"{spec.etiqueta}: no contestó a tiempo.")
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return LlmError(
            f"{spec.etiqueta}: no se pudo conectar a {spec.base}. "
            f"¿Está prendido el servidor? ({getattr(exc, 'reason', exc)})"
        )
    return LlmError(f"{spec.etiqueta}: {exc}")


def _mensaje_de_error(cuerpo: str) -> str:
    """El `error.message` que devuelven casi todos, sin el JSON alrededor."""
    try:
        data = json.loads(cuerpo)
    except (json.JSONDecodeError, TypeError):
        return ""
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or "")
    if isinstance(error, str):
        return error
    return str(data.get("message") or "") if isinstance(data, dict) else ""


def _lineas(response) -> Iterator[str]:
    for raw in response:
        line = raw.decode("utf-8", errors="replace").strip()
        if line:
            yield line


def _clave(spec: CliSpec) -> str:
    valor = keys.get(spec.id, spec.api_key_env)
    if not valor and spec.necesita_clave:
        donde = f" o exportá {spec.api_key_env}" if spec.api_key_env else ""
        raise NotAuthenticated(
            f"{spec.etiqueta}: falta la clave de API. "
            f"Pegala en Ajustes ▸ Modelos{donde}."
        )
    return valor


# ---------------------------------------------------------------------- ollama

def ollama_tags(base: str, timeout: float = SONDEO_S) -> list[dict[str, Any]]:
    """Los modelos que ya están bajados. Levanta si el demonio no está."""
    with _request(f"{base}/api/tags", timeout=timeout) as res:
        return json.loads(res.read()).get("models") or []


def ollama_ps(base: str, timeout: float = SONDEO_S) -> list[dict[str, Any]]:
    """Los modelos cargados en memoria ahora mismo."""
    try:
        with _request(f"{base}/api/ps", timeout=timeout) as res:
            return json.loads(res.read()).get("models") or []
    except Exception:  # noqa: BLE001 — saber si está caliente es de más, no crítico
        return []


def _mismo_modelo(a: str, b: str) -> bool:
    """`gemma3` y `gemma3:latest` son el mismo modelo."""
    norm = lambda x: x.split(":")[0] if x.endswith(":latest") else x  # noqa: E731
    return norm(a) == norm(b) or a == b


def ollama_instalado(base: str, modelo: str, timeout: float = SONDEO_S) -> bool:
    return any(_mismo_modelo(m.get("name", ""), modelo) for m in ollama_tags(base, timeout))


def ollama_pull(
    base: str,
    modelo: str,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    timeout: float = 3600.0,
) -> None:
    """Baja un modelo, informando el avance. Es lo que evita tener que ir a la terminal."""
    try:
        with _request(
            f"{base}/api/pull", payload={"model": modelo, "stream": True}, timeout=timeout
        ) as res:
            for line in _lineas(res):
                try:
                    evento = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if evento.get("error"):
                    raise LlmError(f"ollama no pudo bajar {modelo!r}: {evento['error']}")
                if on_progress:
                    on_progress(evento)
    except (urllib.error.URLError, OSError) as exc:
        raise LlmError(
            f"no se pudo hablar con ollama en {base}. ¿Está corriendo? ({exc})"
        ) from exc


def ollama_precargar(base: str, modelo: str, keep_alive: Any = "30m") -> None:
    """Deja el modelo en memoria. La primera respuesta de la reunión deja de pagar la carga."""
    try:
        with _request(
            f"{base}/api/generate",
            payload={"model": modelo, "prompt": "", "keep_alive": keep_alive},
            timeout=300.0,
        ) as res:
            res.read()
    except (urllib.error.URLError, OSError) as exc:
        raise LlmError(f"no se pudo precargar {modelo!r} en ollama: {exc}") from exc


def _b64(images: Sequence[bytes]) -> list[str]:
    return [base64.b64encode(image).decode("ascii") for image in images]


_VISION: dict[tuple[str, str], bool] = {}


def ollama_vision(base: str, modelo: str, timeout: float = SONDEO_S) -> bool:
    """Si el modelo de ollama entiende imágenes. Lo dice `/api/show` en `capabilities`.

    Se recuerda: lo que sabe hacer un modelo bajado no cambia mientras corre la app. Un
    ollama viejo que no informa capacidades cuenta como que no ve.
    """
    clave = (base, modelo)
    if clave not in _VISION:
        try:
            with _request(f"{base}/api/show", payload={"model": modelo}, timeout=timeout) as res:
                capacidades = json.loads(res.read()).get("capabilities") or []
        except (urllib.error.URLError, OSError, ValueError):
            return False  # sin respuesta no se recuerda: puede ser que ollama esté apagado
        _VISION[clave] = "vision" in capacidades
    return _VISION[clave]


def _run_ollama(
    spec: CliSpec,
    prompt: str,
    on_chunk: Callable[[str], None] | None,
    timeout_s: float,
    images: Sequence[bytes] = (),
) -> str:
    opciones = dict(spec.opciones)
    mensaje: dict[str, Any] = {"role": "user", "content": prompt}
    if images:
        mensaje["images"] = _b64(images)
    payload: dict[str, Any] = {
        "model": spec.modelo,
        "messages": [mensaje],
        "stream": True,
        "keep_alive": opciones.pop("keep_alive", "30m"),
    }
    # `think` sólo se manda si se declaró: los modelos que no razonan devuelven un error
    # si se les manda la opción, aunque sea para apagarla.
    if "think" in opciones:
        payload["think"] = opciones.pop("think")
    if opciones:
        payload["options"] = opciones

    def pedir(cuerpo: dict[str, Any]) -> str:
        partes: list[str] = []
        with _request(f"{spec.base}/api/chat", payload=cuerpo, timeout=timeout_s) as res:
            for line in _lineas(res):
                try:
                    evento = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if evento.get("error"):
                    raise LlmError(f"{spec.etiqueta}: {evento['error']}")
                pieza = (evento.get("message") or {}).get("content") or ""
                if pieza:
                    partes.append(pieza)
                    if on_chunk:
                        on_chunk(pieza)
                if evento.get("done"):
                    break
        return "".join(partes)

    try:
        return pedir(payload)
    except urllib.error.HTTPError as exc:
        cuerpo = ""
        try:
            cuerpo = exc.read().decode(errors="replace")
        except Exception:  # noqa: BLE001
            pass
        # Los modelos que no razonan rechazan `think`, incluso en false. Se reintenta sin
        # la opción en vez de hacerle elegir otro modelo al usuario.
        if "think" in payload and "thinking" in cuerpo.lower():
            payload.pop("think")
            try:
                return pedir(payload)
            except Exception as otra:  # noqa: BLE001
                raise _http_error(otra, spec) from otra
        raise LlmError(f"{spec.etiqueta}: {_mensaje_de_error(cuerpo) or cuerpo or exc}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise _http_error(exc, spec) from exc


# ---------------------------------------------------------------------- OpenAI y compatibles

def openai_models(spec: CliSpec, timeout: float = SONDEO_S) -> list[str]:
    """Los modelos que ofrece un servidor compatible. Es lo que llena el desplegable."""
    headers = {}
    clave = keys.get(spec.id, spec.api_key_env)
    if clave:
        headers["Authorization"] = f"Bearer {clave}"
    with _request(f"{spec.base}/models", headers=headers, timeout=timeout) as res:
        data = json.loads(res.read()).get("data") or []
    return sorted(str(m.get("id")) for m in data if m.get("id"))


def _run_openai(
    spec: CliSpec,
    prompt: str,
    on_chunk: Callable[[str], None] | None,
    timeout_s: float,
    images: Sequence[bytes] = (),
) -> str:
    clave = _clave(spec)
    headers = {"Authorization": f"Bearer {clave}"} if clave else {}
    contenido: Any = prompt
    if images:
        contenido = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{dato}"}}
            for dato in _b64(images)
        ]
    payload: dict[str, Any] = {
        "model": spec.modelo,
        "messages": [{"role": "user", "content": contenido}],
        "stream": True,
        **{k: v for k, v in spec.opciones.items() if k not in ("keep_alive", "think")},
    }

    partes: list[str] = []
    try:
        with _request(
            f"{spec.base}/chat/completions", payload=payload, headers=headers, timeout=timeout_s
        ) as res:
            for line in _lineas(res):
                if not line.startswith("data:"):
                    continue
                dato = line[5:].strip()
                if dato == "[DONE]":
                    break
                try:
                    evento = json.loads(dato)
                except json.JSONDecodeError:
                    continue
                for choice in evento.get("choices") or []:
                    pieza = (choice.get("delta") or {}).get("content") or ""
                    if pieza:
                        partes.append(pieza)
                        if on_chunk:
                            on_chunk(pieza)
    except (urllib.error.URLError, OSError) as exc:
        raise _http_error(exc, spec) from exc
    return "".join(partes)


# ---------------------------------------------------------------------- Anthropic

def _run_anthropic(
    spec: CliSpec,
    prompt: str,
    on_chunk: Callable[[str], None] | None,
    timeout_s: float,
    images: Sequence[bytes] = (),
) -> str:
    clave = _clave(spec)
    contenido: Any = prompt
    if images:
        contenido = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": dato}}
            for dato in _b64(images)
        ] + [{"type": "text", "text": prompt}]
    payload: dict[str, Any] = {
        "model": spec.modelo,
        "max_tokens": int(spec.opciones.get("max_tokens", 4096)),
        "messages": [{"role": "user", "content": contenido}],
        "stream": True,
    }
    if "temperature" in spec.opciones:
        payload["temperature"] = spec.opciones["temperature"]

    partes: list[str] = []
    try:
        with _request(
            f"{spec.base}/v1/messages",
            payload=payload,
            headers={"x-api-key": clave, "anthropic-version": "2023-06-01"},
            timeout=timeout_s,
        ) as res:
            for line in _lineas(res):
                if not line.startswith("data:"):
                    continue
                try:
                    evento = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if evento.get("type") == "content_block_delta":
                    pieza = (evento.get("delta") or {}).get("text") or ""
                    if pieza:
                        partes.append(pieza)
                        if on_chunk:
                            on_chunk(pieza)
                elif evento.get("type") == "error":
                    raise LlmError(f"{spec.etiqueta}: {_mensaje_de_error(json.dumps(evento))}")
    except (urllib.error.URLError, OSError) as exc:
        raise _http_error(exc, spec) from exc
    return "".join(partes)


# ---------------------------------------------------------------------- despacho

RUNNERS = {
    "ollama": _run_ollama,
    "openai": _run_openai,
    "anthropic": _run_anthropic,
}


def run(
    spec: CliSpec,
    prompt: str,
    on_chunk: Callable[[str], None] | None = None,
    timeout_s: float = 120.0,
    images: Sequence[bytes] = (),
) -> str:
    """Manda el prompt por HTTP y devuelve el texto. Las CLI no pasan por acá.

    `images` son JPEG que van junto al prompt, para los modelos que ven (ADR-055).
    """
    runner = RUNNERS.get(spec.tipo)
    if runner is None:
        raise LlmError(f"{spec.etiqueta}: no sé hablar con un modelo de tipo {spec.tipo!r}.")
    texto = runner(spec, prompt, on_chunk, timeout_s, images).strip()
    if not texto:
        raise LlmError(f"{spec.etiqueta}: contestó vacío.")
    return texto


# ---------------------------------------------------------------------- estado

# El estado se consulta seguido —cada vez que la ventana pinta el desplegable— y sondear
# un servidor cuesta hasta dos segundos. Se recuerda un rato; el panel de modelos pide
# fresco cuando el usuario está mirando.
_CACHE: dict[str, tuple[float, "Estado"]] = {}
_CACHE_LOCK = threading.Lock()


def olvidar_estado(model_id: str = "") -> None:
    """Tira el estado recordado. Se llama al guardar el catálogo o una clave."""
    with _CACHE_LOCK:
        if model_id:
            _CACHE.pop(model_id, None)
        else:
            _CACHE.clear()


def status(spec: CliSpec, max_age: float = 0.0) -> Estado:
    """Si el modelo puede contestar ahora, y si no, qué falta.

    Se consulta antes de mandar nada: enterarse de que el modelo no está bajado a mitad
    de una reunión, después de esperar el timeout, es la peor forma de enterarse.
    """
    if max_age > 0:
        with _CACHE_LOCK:
            guardado = _CACHE.get(spec.id)
        if guardado and time.monotonic() - guardado[0] < max_age:
            return guardado[1]

    estado = _status(spec)
    with _CACHE_LOCK:
        _CACHE[spec.id] = (time.monotonic(), estado)
    return estado


def _status(spec: CliSpec) -> Estado:
    try:
        if spec.tipo == "cli":
            ruta = which(spec.binario)
            if ruta is None:
                return Estado(
                    FALTA_BINARIO,
                    f"{spec.binario!r} no está instalado o no está en el PATH.",
                    accion="instalar",
                )
            return Estado(LISTO, ruta)

        if spec.tipo == "ollama":
            try:
                tags = ollama_tags(spec.base)
            except (urllib.error.URLError, OSError):
                return Estado(
                    SERVIDOR_CAIDO,
                    f"ollama no contesta en {spec.base}. Abrí la app de Ollama o corré `ollama serve`.",
                    accion="instalar",
                )
            if not any(_mismo_modelo(m.get("name", ""), spec.modelo) for m in tags):
                return Estado(
                    FALTA_MODELO,
                    f"el modelo {spec.modelo!r} no está bajado.",
                    accion="bajar",
                )
            cargado = any(_mismo_modelo(m.get("name", ""), spec.modelo) for m in ollama_ps(spec.base))
            return Estado(LISTO, "cargado en memoria" if cargado else "", cargado=cargado)

        if spec.tipo in ("openai", "anthropic"):
            if spec.necesita_clave and not keys.has(spec.id, spec.api_key_env):
                donde = f" o exportá {spec.api_key_env}" if spec.api_key_env else ""
                return Estado(SIN_CLAVE, f"falta la clave de API{donde}.", accion="clave")
            if spec.local:
                # Un servidor local se prende y se apaga; preguntarle si está es barato y
                # evita mandar la reunión a un puerto muerto.
                try:
                    _request(f"{spec.base}/models", timeout=SONDEO_S).close()
                except urllib.error.HTTPError:
                    pass  # contesta: está vivo aunque no le guste la ruta
                except (urllib.error.URLError, OSError):
                    return Estado(
                        SERVIDOR_CAIDO,
                        f"no contesta nada en {spec.base}. Prendé el servidor local.",
                        accion="instalar",
                    )
            return Estado(LISTO)
    except Exception as exc:  # noqa: BLE001 — un estado no puede tumbar la ventana
        log.exception("no se pudo consultar el estado de %s", spec.id)
        return Estado(ERROR, str(exc))

    return Estado(ERROR, f"tipo desconocido: {spec.tipo!r}")


def ve_imagenes(spec: CliSpec) -> bool:
    """Si a este modelo se le puede mandar una captura de pantalla.

    Sólo modelos locales: la pantalla puede mostrar cualquier cosa —mails, otras
    ventanas, claves— y no sale de la máquina. Una CLI recibe texto por stdin, así que
    tampoco. En ollama se pregunta; un servidor compatible con OpenAI no informa qué
    sabe hacer el modelo, así que se le cree al usuario que lo puso. Ver ADR-055.
    """
    if not spec.local:
        return False
    if spec.tipo == "ollama":
        return ollama_vision(spec.base, spec.modelo)
    return spec.tipo == "openai"


def ready(spec: CliSpec, max_age: float = 0.0) -> bool:
    return status(spec, max_age).ok


def probar(spec: CliSpec, runner: Callable[[CliSpec, str], str]) -> dict[str, Any]:
    """Le hace una pregunta mínima y mide cuánto tardó. Es el botón "Probar"."""
    t0 = time.monotonic()
    texto = runner(spec, "Contestá solamente con la palabra: listo")
    return {
        "ok": True,
        "texto": texto.strip()[:200],
        "elapsed": round(time.monotonic() - t0, 2),
    }
