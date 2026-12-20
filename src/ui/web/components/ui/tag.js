import { h } from "../../lib/dom.js";

/** Etiqueta de una respuesta: de qué tipo es sin tener que leerla.
 *
 * El id viaja desde `config/prompts.yaml` (`etiqueta:` de cada plantilla) y el color
 * sale de `data-tag` en styles/components/tag.css. El nombre visible vive acá porque es
 * texto de la ventana: en el YAML sólo se declara a qué familia pertenece la plantilla.
 */
const NOMBRES = {
  respuesta: "Respuesta",
  ampliacion: "Ampliación",
  traduccion: "Traducción",
  explicacion: "Explicación",
  resumen: "Resumen",
  pregunta: "Pregunta",
  titulo: "Título",
  pantalla: "Pantalla",
};

export const tagName = (tag) => NOMBRES[tag] || NOMBRES.respuesta;

export function Tag({ tag, count, title } = {}) {
  return h("span", {
    class: "tag",
    dataset: { tag: tag || "respuesta" },
    title: title || null,
    text: count === undefined ? tagName(tag) : `${tagName(tag)} ${count}`,
  });
}
