"""Carga de las plantillas de prompts desde config/prompts.yaml."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from string import Formatter
from typing import Any

import yaml

from src.llm import models
from src.llm.models import CliSpec

log = logging.getLogger(__name__)

DEFAULT_CONFIG = Path("config/prompts.yaml")

# Lo único que se le pasa a una plantilla. Cualquier otro marcador es un typo, y es mejor
# que falle al cargar el archivo que a mitad de una reunión.
# `respuesta` es la respuesta corta que ya se dio, para que una plantilla pueda
# ampliarla en vez de empezar de cero.
# `pregunta` es lo que el usuario escribió a mano en la barra de la reunión.
PLACEHOLDERS = frozenset(
    {"fragmento", "contexto", "idioma", "respuesta", "instrucciones", "pregunta"}
)

# Con qué se etiqueta cada respuesta en la ventana. La etiqueta es lo que permite
# distinguir de un vistazo una ampliación de una traducción cuando el panel ya tiene
# diez tarjetas parecidas. Ver ADR-040.
ETIQUETAS = frozenset(
    {"respuesta", "ampliacion", "traduccion", "explicacion", "resumen", "pregunta", "titulo",
     "pantalla"}
)


@dataclass(frozen=True, slots=True)
class PromptTemplate:
    id: str
    nombre: str
    descripcion: str
    plantilla: str
    # Etiqueta corta para los botones que aparecen encima de cada frase. Si no está,
    # se usa `nombre`, que suele ser demasiado largo para un botón chico.
    corto: str = ""
    # "fragmento" (contestar en el idioma de lo que se dijo) o "propio" (en el idioma
    # en el que leo). Traducir al mismo idioma del original no traduce nada.
    idioma: str = "propio"
    # CLI preferida para esta plantilla. Si no está instalada, se usa la de siempre.
    cli: str = ""
    # Id de la plantilla que amplía a esta. La ventana la dispara sola apenas
    # termina la respuesta corta, para que la larga se vaya escribiendo mientras
    # se lee la corta.
    ampliar_con: str = ""
    # "fragmento" (corre sobre las frases elegidas) o "sesion" (corre sobre la reunión
    # entera, desde el botón de resumen). Las de sesión no se ofrecen como botón encima
    # de cada frase: sobre una sola frase no querrían decir nada.
    # "pantalla" corre sobre una captura de la pantalla del anfitrión más lo último que
    # se dijo, y sólo con un modelo local que ve. Tiene su propio botón. Ver ADR-055.
    alcance: str = "fragmento"
    # Familia a la que pertenece la respuesta, para etiquetarla en el panel.
    etiqueta: str = "respuesta"
    # Pasos internos de otra plantilla —resumir un tramo, nombrar la reunión—. No se
    # ofrecen en el menú: el usuario no los pide, los dispara la plantilla que los usa.
    oculto: bool = False

    @property
    def usa_respuesta(self) -> bool:
        """Si la plantilla necesita una respuesta previa para tener sentido.

        Las que amplían algo ya contestado no se pueden ofrecer sueltas: sin
        `{respuesta}` el prompt queda con un hueco vacío.
        """
        return "{respuesta}" in self.plantilla

    @property
    def usa_pregunta(self) -> bool:
        """Si la plantilla necesita una pregunta escrita a mano.

        Tampoco se ofrece como botón: sin el texto que escribe el usuario, el prompt
        queda preguntando la nada.
        """
        return "{pregunta}" in self.plantilla and not self.usa_pantalla

    @property
    def usa_pantalla(self) -> bool:
        """Si va con una captura de la pantalla. La pregunta es opcional: sin ella, el
        sidecar pone una por defecto."""
        return self.alcance == "pantalla"

    def render(
        self,
        fragmento: str,
        contexto: str = "",
        idioma: str = "español",
        respuesta: str = "",
        instrucciones: str = "",
        pregunta: str = "",
    ) -> str:
        return self.plantilla.format(
            fragmento=fragmento,
            contexto=contexto,
            idioma=idioma,
            respuesta=respuesta,
            instrucciones=instrucciones,
            pregunta=pregunta,
        )


# `CliSpec` se define en `models.py`, que es quien sabe de tipos de modelo y de guardar
# el catálogo. Se reexporta acá porque medio repo lo importa de este módulo.
__all__ = ["Config", "CliSpec", "PromptTemplate", "load"]


@dataclass(frozen=True, slots=True)
class Config:
    prompts: dict[str, PromptTemplate]
    candidates: tuple[CliSpec, ...]
    timeout_s: float
    # Dónde está el catálogo que la ventana puede reescribir.
    catalog_path: Path = models.DEFAULT_PATH


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


def load(path: Path | str = DEFAULT_CONFIG, catalog: Path | str | None = None) -> Config:
    path = Path(path)
    if not path.exists():
        raise RuntimeError(f"No existe {path}. Es donde viven las plantillas de prompts.")

    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    prompts: dict[str, PromptTemplate] = {}
    for entry in raw.get("prompts") or []:
        missing = {"id", "nombre", "plantilla"} - set(entry)
        if missing:
            raise RuntimeError(f"{path}: a un prompt le faltan campos: {sorted(missing)}")

        unknown = _placeholders(entry["plantilla"]) - PLACEHOLDERS
        if unknown:
            raise RuntimeError(
                f"{path}: el prompt {entry['id']!r} usa marcadores que no existen: "
                f"{sorted(unknown)}. Disponibles: {sorted(PLACEHOLDERS)}"
            )

        prompts[entry["id"]] = PromptTemplate(
            id=entry["id"],
            nombre=entry["nombre"],
            descripcion=entry.get("descripcion", ""),
            plantilla=entry["plantilla"],
            corto=entry.get("corto") or entry["nombre"],
            idioma=entry.get("idioma", "propio"),
            cli=entry.get("cli", ""),
            ampliar_con=entry.get("ampliar_con", ""),
            alcance=entry.get("alcance", "fragmento"),
            etiqueta=entry.get("etiqueta", "respuesta"),
            oculto=bool(entry.get("oculto", False)),
        )

    for template in prompts.values():
        if template.ampliar_con and template.ampliar_con not in prompts:
            raise RuntimeError(
                f"{path}: el prompt {template.id!r} amplía con "
                f"{template.ampliar_con!r}, que no existe."
            )
        if template.idioma not in ("fragmento", "propio"):
            raise RuntimeError(
                f"{path}: el prompt {template.id!r} tiene idioma={template.idioma!r}. "
                f"Sólo valen 'fragmento' y 'propio'."
            )
        if template.alcance not in ("fragmento", "sesion", "pantalla"):
            raise RuntimeError(
                f"{path}: el prompt {template.id!r} tiene alcance={template.alcance!r}. "
                f"Sólo valen 'fragmento', 'sesion' y 'pantalla'."
            )
        if template.etiqueta not in ETIQUETAS:
            raise RuntimeError(
                f"{path}: el prompt {template.id!r} tiene etiqueta={template.etiqueta!r}. "
                f"Sólo valen {sorted(ETIQUETAS)}. La ventana pinta una por etiqueta."
            )

    if not prompts:
        raise RuntimeError(f"{path}: no hay ningún prompt definido.")

    cli = raw.get("cli") or {}
    timeout_s = float(cli.get("timeout_s", 120))

    # El catálogo de modelos vive en su propio archivo, que la ventana puede reescribir.
    # `prompts.yaml` sigue siendo la fuente la primera vez: se migra y no se lo toca más.
    catalog_path = catalog or models.DEFAULT_PATH
    cargado = models.load_catalog(catalog_path)
    if cargado is not None:
        candidates, timeout_s = cargado
    else:
        candidates = tuple(
            models.migrar_ollama(c) for c in models.parse_all(cli.get("candidatos") or [])
        )
        if candidates:
            try:
                models.save_catalog(candidates, timeout_s, catalog_path)
                log.info("catálogo de modelos migrado a %s", catalog_path)
            except OSError:
                log.warning("no se pudo escribir %s; se sigue con lo de %s", catalog_path, path)

    if not candidates:
        raise RuntimeError(
            f"No hay ningún modelo configurado. Agregá uno en Ajustes ▸ Modelos, "
            f"o escribilo en {catalog_path}."
        )

    return Config(
        prompts=prompts,
        candidates=candidates,
        timeout_s=timeout_s,
        catalog_path=Path(catalog_path),
    )
