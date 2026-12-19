import { h } from "../../lib/dom.js";

/** Botón.
 *
 * `variant` elige el peso visual (primary, destructive, ghost, secondary, inverted) y
 * `size` el tamaño (sm, xs, icon). El aspecto vive entero en
 * styles/components/button.css: acá sólo se elige la variante.
 */
export function Button({ label, variant, size, title, onClick, ...rest } = {}) {
  return h("button", {
    class: "btn",
    type: "button",
    text: label,
    title: title || null,
    dataset: { variant, size },
    on: { click: onClick },
    ...rest,
  });
}
