"""Las claves de API de los modelos remotos.

En el repo no va ninguna clave: `config/modelos.yaml` se versiona y termina en el bundle.
Las claves viven fuera, en `~/.config/nubara-talk/claves.json` con permisos 0600, y sólo
las lee el sidecar. La ventana nunca recibe el valor de una clave: pregunta si está y
manda una nueva cuando el usuario la escribe. Ver ADR-044.

Si la clave ya está en el entorno —`OPENAI_API_KEY` y compañía—, esa gana: quien ya las
tiene exportadas no tiene que copiarlas otra vez.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import threading
from pathlib import Path

log = logging.getLogger(__name__)

STORE = Path.home() / ".config" / "nubara-talk" / "claves.json"

_lock = threading.Lock()


def _read() -> dict[str, str]:
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        log.warning("no se pudo leer %s; se ignora", STORE)
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(raw, dict)}


def _write(data: dict[str, str]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    # Se escribe al lado y se renombra: un corte a mitad de camino no deja el archivo
    # de claves truncado.
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(STORE)


def get(model_id: str, env_var: str = "") -> str:
    """La clave de un modelo: primero el entorno, después el archivo local."""
    if env_var:
        value = os.environ.get(env_var, "").strip()
        if value:
            return value
    with _lock:
        return _read().get(model_id, "").strip()


def has(model_id: str, env_var: str = "") -> bool:
    return bool(get(model_id, env_var))


def source(model_id: str, env_var: str = "") -> str:
    """De dónde salió la clave, para poder decírselo al usuario."""
    if env_var and os.environ.get(env_var, "").strip():
        return env_var
    with _lock:
        return "guardada en esta máquina" if _read().get(model_id, "").strip() else ""


def set_key(model_id: str, value: str) -> None:
    """Guarda o borra la clave de un modelo. Con `value` vacío, la borra."""
    with _lock:
        data = _read()
        clean = (value or "").strip()
        if clean:
            data[model_id] = clean
        else:
            data.pop(model_id, None)
        _write(data)


def forget(model_id: str) -> None:
    set_key(model_id, "")
